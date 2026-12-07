"""
Read-only step implementations for CI/CD and cluster status checks.

These steps query external systems (Argo Workflows, kubectl proxy) without
mutating any state. Each step class encapsulates the logic for a specific
read operation following the Action Execution Model.
"""

import json
import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)


@dataclass
class StepResult:
    """Standardized result from step execution."""
    success: bool
    data: dict[str, Any]
    error: str | None = None


class CIStatusStep:
    """
    Query the ardenone-cluster CI lane for the latest repo workflow.

    Returns workflow status, name, and timestamp. Handles timeout and error cases.
    """

    DEFAULT_KUBECTL_SERVER = "http://traefik-ardenone-cluster:8001"
    NAMESPACE = "ci"
    CLUSTER = "ardenone-cluster"
    REPO_LABEL = "ci.ardenone.com/repo"

    def __init__(self, kubectl_server: str = DEFAULT_KUBECTL_SERVER, timeout: int = 15):
        """
        Initialize CI status step.

        Args:
            kubectl_server: Read-only kubectl proxy for the CI cluster
            timeout: Query timeout in seconds
        """
        self.kubectl_server = kubectl_server
        self.timeout = timeout
        self.cluster = self.CLUSTER

    async def execute(
        self,
        project_slug: str | None,
        **kwargs,
    ) -> StepResult:
        """
        Execute CI status query for project.

        Args:
            project_slug: Repository slug used to build the lane repo label

        Returns:
            StepResult with workflow status information
        """
        logger.info(f"Executing ci_status step for project '{project_slug}'")
        repo_label = f"jedarden-{project_slug}" if project_slug else None

        try:
            # Build kubectl command to query workflows
            cmd = [
                "kubectl",
                f"--server={self.kubectl_server}",
                "get", "workflows", "-n", self.NAMESPACE,
            ]

            # Lane workflows are labelled by Forgejo repository, not project.
            if repo_label:
                cmd.extend(["-l", f"{self.REPO_LABEL}={repo_label}"])

            cmd.extend([
                "--sort-by=.metadata.creationTimestamp",
                "-o", "json",
            ])

            # Execute kubectl command
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )

            if result.returncode != 0:
                return StepResult(
                    success=False,
                    data={"cluster": self.cluster, "repo_label": repo_label},
                    error=f"kubectl get workflows failed: {result.stderr}",
                )

            # Parse workflow data
            workflows_data = json.loads(result.stdout)
            if not isinstance(workflows_data, dict) or not isinstance(workflows_data.get("items"), list):
                raise ValueError("Workflow response must contain an items list")
            workflows = workflows_data.get("items", [])

            # Get the most recent workflow (last in sorted list)
            recent_workflow = workflows[-1] if workflows else None

            if not recent_workflow:
                return StepResult(
                    success=True,
                    data={
                        "status": "no_workflows",
                        "reason": (
                            f"No CI lane runs yet for repo {repo_label}"
                            if repo_label else "No CI lane runs yet"
                        ),
                        "cluster": self.cluster,
                        "project_slug": project_slug,
                        "repo_label": repo_label,
                    },
                )

            # Extract workflow information
            phase = recent_workflow.get("status", {}).get("phase", "Unknown")
            workflow_name = recent_workflow.get("metadata", {}).get("name", "unknown")
            created_at = recent_workflow.get("metadata", {}).get("creationTimestamp", "")
            message = recent_workflow.get("status", {}).get("message", "")
            metadata = recent_workflow.get("metadata", {})
            outputs = recent_workflow.get("status", {}).get("outputs", {}) or {}
            parameters = {
                item.get("name"): item.get("value")
                for item in outputs.get("parameters", [])
                if isinstance(item, dict)
            }
            image_data = {}
            for field in ("image_tag", "image_digest", "registry_path"):
                aliases = (field, field.replace("_", "-"))
                image_data[field] = next(
                    (
                        source[alias]
                        for source in (parameters, metadata.get("annotations", {}), metadata.get("labels", {}))
                        for alias in aliases
                        if isinstance(source, dict) and source.get(alias)
                    ),
                    None,
                )

            # Map Argo workflow phases to simple status
            status_mapping = {
                "Succeeded": "success",
                "Failed": "failed",
                "Running": "running",
                "Pending": "pending",
                "Error": "error",
            }
            simple_status = status_mapping.get(phase, "unknown")

            return StepResult(
                success=True,
                data={
                    "status": simple_status,
                    "phase": phase,
                    "workflow_name": workflow_name,
                    "created_at": created_at,
                    "message": message,
                    "cluster": self.cluster,
                    "project_slug": project_slug,
                    **image_data,
                },
            )

        except subprocess.TimeoutExpired:
            return StepResult(
                success=False,
                data={"cluster": self.cluster, "repo_label": repo_label},
                error="CI status check timed out",
            )
        except json.JSONDecodeError as e:
            return StepResult(
                success=False,
                data={"cluster": self.cluster, "repo_label": repo_label},
                error=f"Failed to parse workflow data: {e}",
            )
        except Exception as e:
            return StepResult(
                success=False,
                data={"cluster": self.cluster, "repo_label": repo_label},
                error=f"Failed to check CI status: {e}",
            )


class ImageTagStep:
    """
    Extract image tag/digest from CI workflow output.

    Never returns :latest — always a specific tag or digest.
    """

    def __init__(self):
        """Initialize image tag extraction step."""
        pass

    async def execute(
        self,
        ci_status_result: StepResult | None = None,
        **kwargs,
    ) -> StepResult:
        """
        Extract image tag from CI status result.

        Args:
            ci_status_result: Result from CIStatusStep execution

        Returns:
            StepResult with image tag and registry path
        """
        logger.info("Executing image_tag step")

        if ci_status_result is None or not ci_status_result.success:
            return StepResult(
                success=False,
                data={},
                error="CI status result not provided or failed",
            )

        workflow_data = ci_status_result.data
        if workflow_data.get("status") not in (None, "success"):
            return StepResult(success=False, data={}, error="CI workflow did not succeed")

        workflow_name = workflow_data.get("workflow_name", "")
        if isinstance(workflow_name, str) and workflow_name.lower().endswith("-latest"):
            return StepResult(success=False, data={}, error="Refusing to return :latest tag")
        digest = workflow_data.get("image_digest")
        tag = workflow_data.get("image_tag")
        if not tag and isinstance(digest, str):
            tag = digest
        if not tag and isinstance(workflow_name, str):
            match = re.search(r"sha256:[0-9a-fA-F]{12,64}|(?:^|[-_])(v?\d+\.\d+\.\d+(?:[.-][a-zA-Z0-9]+)*)$", workflow_name)
            if match:
                tag = match.group(1) or match.group(0)
        if not isinstance(tag, str) or not tag.strip():
            return StepResult(success=False, data={}, error="CI workflow has no image tag or digest")
        tag = tag.strip()

        if tag.lower().split(":")[-1] == "latest":
            return StepResult(
                success=False,
                data={"tag": tag},
                error="Refusing to return :latest tag",
            )
        if not (
            re.fullmatch(r"sha256:[0-9a-fA-F]{12,64}", tag)
            or re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", tag)
        ):
            return StepResult(success=False, data={}, error="CI image tag is invalid")
        if digest is not None and (
            not isinstance(digest, str)
            or not re.fullmatch(r"sha256:[0-9a-fA-F]{12,64}", digest)
        ):
            return StepResult(success=False, data={}, error="CI image digest is invalid")

        project_slug = kwargs.get("project_slug") or workflow_data.get("project_slug")
        if not isinstance(project_slug, str) or not project_slug.strip():
            return StepResult(success=False, data={}, error="Project slug is required for image tag")
        project_cfg = kwargs.get("project_cfg") or {}
        registry_path = workflow_data.get("registry_path")
        if not registry_path:
            repository = project_cfg.get("image_repository") or f"ronaldraygun/{project_slug}"
            if not isinstance(repository, str) or not repository.strip():
                return StepResult(success=False, data={}, error="image_repository must be a non-empty string")
            registry_path = f"{repository}@{tag}" if tag.startswith("sha256:") else f"{repository}:{tag}"
        if not isinstance(registry_path, str) or registry_path.lower().endswith(":latest"):
            return StepResult(success=False, data={}, error="Refusing to return :latest tag")
        expected_suffix = f"@{tag}" if tag.startswith("sha256:") else f":{tag}"
        if not registry_path.endswith(expected_suffix):
            return StepResult(success=False, data={}, error="Registry path does not match CI image tag")

        return StepResult(
            success=True,
            data={
                "tag": tag,
                "registry_path": registry_path,
                "digest": digest or (tag if tag.startswith("sha256:") else None),
                "project_slug": project_slug,
            },
        )


class PodStatusStep:
    """
    Query kubectl proxy for pod status in namespace.

    Returns pod names, phases, and ready counts. Handles proxy timeout and errors.
    """

    def __init__(
        self,
        proxy_url: str | None = None,
        timeout: float = 10.0,
    ):
        """
        Initialize pod status step.

        Args:
            proxy_url: Override kubectl proxy URL (auto-detected if None)
            timeout: HTTP request timeout in seconds
        """
        self.proxy_url = proxy_url
        self.timeout = timeout

    async def execute(
        self,
        namespace: str,
        cluster: str | None = None,
        **kwargs,
    ) -> StepResult:
        """
        Execute pod status query for namespace.

        Args:
            namespace: Kubernetes namespace to query
            cluster: Cluster name for proxy lookup

        Returns:
            StepResult with pod status information
        """
        logger.info(f"Executing pod_status step for namespace '{namespace}'")

        if not namespace:
            return StepResult(
                success=False,
                data={},
                error="Namespace is required",
            )

        # Get proxy URL if not overridden
        proxy_url = self.proxy_url or self._get_cluster_proxy(cluster)
        if not proxy_url:
            return StepResult(
                success=False,
                data={"namespace": namespace, "cluster": cluster},
                error=f"Cluster '{cluster}' has no proxy configured",
            )

        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=False) as client:
                response = await client.get(
                    f"{proxy_url}/api/v1/namespaces/{namespace}/pods",
                    headers={"Accept": "application/json"}
                )
                response.raise_for_status()

                pod_data = response.json()
                pods = pod_data.get("items", [])

                # Extract pod information
                pod_list = []
                phase_counts = {"Running": 0, "Pending": 0, "Failed": 0, "Succeeded": 0, "Unknown": 0}

                for pod in pods:
                    pod_name = pod.get("metadata", {}).get("name", "unknown")
                    phase = pod.get("status", {}).get("phase", "Unknown")

                    # Count ready containers
                    container_statuses = pod.get("status", {}).get("containerStatuses", [])
                    ready_count = sum(
                        1 for cs in container_statuses if cs.get("ready", False)
                    )
                    total_containers = len(container_statuses)

                    phase_counts[phase] = phase_counts.get(phase, 0) + 1

                    pod_list.append({
                        "name": pod_name,
                        "phase": phase,
                        "ready": ready_count,
                        "total": total_containers,
                        "ready_ratio": f"{ready_count}/{total_containers}",
                    })

                return StepResult(
                    success=True,
                    data={
                        "total_pods": len(pods),
                        "phase_counts": phase_counts,
                        "pods": pod_list,
                        "namespace": namespace,
                        "cluster": cluster,
                    },
                )

        except httpx.HTTPError as e:
            return StepResult(
                success=False,
                data={"namespace": namespace, "cluster": cluster},
                error=f"Failed to get pod status: {e}",
            )
        except Exception as e:
            return StepResult(
                success=False,
                data={"namespace": namespace, "cluster": cluster},
                error=f"Unexpected error: {e}",
            )

    def _get_cluster_proxy(self, cluster: str | None) -> str | None:
        """Get kubectl proxy URL for a cluster from config."""
        if not cluster:
            return None

        cluster_config_path = Path(__file__).resolve().parents[3] / "config" / "registry.yaml"

        if not cluster_config_path.exists():
            logger.warning("registry.yaml not found")
            return None

        try:
            import yaml

            with open(cluster_config_path) as f:
                cluster_config = yaml.safe_load(f)

            cluster_entry = cluster_config.get("clusters", {}).get(cluster, {})
            return cluster_entry.get("proxy")

        except Exception as e:
            logger.error(f"Failed to read cluster config: {e}")
            return None
