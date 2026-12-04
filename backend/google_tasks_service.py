"""Google Tasks service for placement application task tracking."""

import os
import logging
import httpx
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any

from shared.models import ErrorCode, ERROR_CODES

logger = logging.getLogger(__name__)


class GoogleTasksService:
    """Google Tasks API integration for application task tracking."""

    def __init__(self):
        self.client_id = os.getenv("GOOGLE_CLIENT_ID", "") or os.getenv("GMAIL_OAUTH_CLIENT_ID", "")
        self.client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "") or os.getenv("GMAIL_OAUTH_CLIENT_SECRET", "")

        self.http_client = httpx.AsyncClient(
            timeout=30.0,
            limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
        )

    async def _get_access_token(self) -> str:
        """Get valid access token from database."""
        try:
            from backend.database import get_session, SettingsModel
            from cryptography.fernet import Fernet

            enc_key = os.getenv("ENCRYPTION_KEY")
            if not enc_key:
                return ""

            f = Fernet(enc_key.encode())

            db = get_session()
            try:
                access_setting = db.query(SettingsModel).filter(SettingsModel.key == "google_access_token").first()
                if access_setting and access_setting.value_encrypted:
                    return f.decrypt(access_setting.value_encrypted.encode()).decode()
            finally:
                db.close()
        except Exception as e:
            logger.error(f"Failed to get access token from database: {e}")
        return ""

    async def _get_credentials(self) -> dict:
        """Get valid credentials for Tasks API."""
        access_token = await self._get_access_token()
        if not access_token:
            return {"error": "no_access_token"}

        return {
            "access_token": access_token,
            "refresh_token": "",  # Not needed for access token flow
        }

    async def create_task(
        self,
        title: str,
        notes: str = "",
        due: Optional[datetime] = None,
        list_id: str = "@default",
    ) -> dict:
        """Create a Google Task for application tracking.

        Args:
            title: Task title (e.g., "Apply to ABC Technologies")
            notes: Additional notes (e.g., application URL, deadline)
            due: Due datetime for the task
            list_id: Tasks list ID (default: "@default")
        """
        try:
            # Build task body
            task = {
                "title": title,
                "notes": notes,
                "status": "needsAction",
            }

            if due:
                # Ensure timezone-aware
                if due.tzinfo is None:
                    due = due.replace(tzinfo=timezone.utc)
                task["due"] = due.isoformat()

            # Make API call
            url = f"https://www.googleapis.com/tasks/v1/lists/{list_id}/tasks"
            access_token = await self._get_access_token()

            response = await self.http_client.post(
                url,
                json=task,
                params={"access_token": access_token},
            )

            if response.status_code == 200:
                result = response.json()
                logger.info(
                    f"Created Tasks task: {title} - {result.get('id', 'no-id')}"
                )
                return {
                    "status": "created",
                    "task_id": result.get("id"),
                }
            elif response.status_code == 401:
                logger.error("[TASKS_Auth_001] Invalid Tasks credentials")
                return {"status": "auth_error", "error": "invalid_credentials"}
            else:
                logger.error(
                    f"[TASKS_001] Tasks API error: {response.status_code} - {response.text}"
                )
                return {
                    "status": "error",
                    "error": f"API error: {response.status_code}",
                }

        except httpx.TimeoutException:
            logger.error("[TASKS_001] Tasks API timeout")
            return {"status": "timeout"}
        except Exception as e:
            logger.error(f"[TASKS_001] Tasks creation failed: {e}")
            return {"status": "error", "error": str(e)}

    async def update_task(
        self,
        task_id: str,
        title: Optional[str] = None,
        notes: Optional[str] = None,
        status: Optional[str] = None,
        due: Optional[datetime] = None,
    ) -> dict:
        """Update a Google Task.

        Args:
            task_id: The task ID to update
            title: New task title
            notes: New notes
            status: New status ("needsAction" or "completed")
            due: New due datetime
        """
        try:
            # Build update body - only include provided fields
            task = {}
            if title is not None:
                task["title"] = title
            if notes is not None:
                task["notes"] = notes
            if status is not None:
                task["status"] = status
            if due is not None:
                if due.tzinfo is None:
                    due = due.replace(tzinfo=timezone.utc)
                task["due"] = due.isoformat()

            if not task:
                return {"status": "no_changes"}

            # Make API call
            url = f"https://www.googleapis.com/tasks/v1/lists/@default/tasks/{task_id}"
            access_token = await self._get_access_token()

            response = await self.http_client.patch(
                url,
                json=task,
                params={"access_token": access_token},
            )

            if response.status_code == 200:
                result = response.json()
                logger.info(f"Updated Tasks task: {task_id}")
                return {
                    "status": "updated",
                    "task_id": task_id,
                }
            elif response.status_code == 401:
                logger.error("[TASKS_Auth_002] Invalid Tasks credentials on update")
                return {"status": "auth_error", "error": "invalid_credentials"}
            else:
                logger.error(
                    f"[TASKS_002] Tasks update error: {response.status_code} - {response.text}"
                )
                return {
                    "status": "error",
                    "error": f"API error: {response.status_code}",
                }

        except httpx.TimeoutException:
            logger.error("[TASKS_002] Tasks API timeout on update")
            return {"status": "timeout"}
        except Exception as e:
            logger.error(f"[TASKS_002] Tasks update failed: {e}")
            return {"status": "error", "error": str(e)}

    async def mark_task_completed(self, task_id: str) -> dict:
        """Mark a task as completed."""
        return await self.update_task(task_id, status="completed")

    async def list_tasks(self, max_results: int = 50) -> list:
        """List upcoming Tasks."""
        try:
            url = f"https://www.googleapis.com/tasks/v1/lists/@default/tasks"
            access_token = await self._get_access_token()

            response = await self.http_client.get(
                url,
                params={
                    "access_token": access_token,
                    "maxResults": max_results,
                    "orderBy": "due",
                    "showCompleted": "false",
                },
            )

            if response.status_code == 200:
                result = response.json()
                return result.get("items", [])
            else:
                logger.error(
                    f"[TASKS_003] List tasks error: {response.status_code}"
                )
                return []
        except Exception as e:
            logger.error(f"[TASKS_003] List tasks failed: {e}")
            return []

    async def delete_task(self, task_id: str) -> dict:
        """Delete a Google Task."""
        try:
            url = f"https://www.googleapis.com/tasks/v1/lists/@default/tasks/{task_id}"
            access_token = await self._get_access_token()

            response = await self.http_client.delete(
                url,
                params={"access_token": access_token},
            )

            if response.status_code == 200:
                logger.info(f"Deleted Tasks task: {task_id}")
                return {"status": "deleted"}
            elif response.status_code == 401:
                logger.error("[TASKS_Auth_004] Invalid Tasks credentials on delete")
                return {"status": "auth_error", "error": "invalid_credentials"}
            else:
                logger.error(
                    f"[TASKS_004] Tasks delete error: {response.status_code}"
                )
                return {"status": "error", "error": f"API error: {response.status_code}"}
        except Exception as e:
            logger.error(f"[TASKS_004] Tasks delete failed: {e}")
            return {"status": "error", "error": str(e)}