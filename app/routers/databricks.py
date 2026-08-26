"""
Azure Databricks router.

Surfaces the live cluster inventory (workspaces + clusters) across every
registered Azure subscription, enriched with any optimization recommendation
that references a given cluster — so the UI can show "all relevant Azure
Databricks clusters" plus, inline, whichever ones have an open/executed
recommendation against them.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from loguru import logger

from app.database import get_db
from app.models.cloud_account import CloudAccount
from app.models.recommendation import Recommendation
from app.services.azure_service import azure_service_from_account

router = APIRouter(prefix="/api/databricks", tags=["databricks"])


def _azure_accounts(db: Session, account_id: Optional[str]):
    q = db.query(CloudAccount).filter(CloudAccount.provider == "azure", CloudAccount.enabled == True)  # noqa: E712
    if account_id:
        q = q.filter(CloudAccount.account_identifier == account_id)
    return q.all()


@router.get("/clusters")
def list_clusters(account_id: Optional[str] = None, db: Session = Depends(get_db)):
    """
    Live inventory of every Azure Databricks cluster the registered
    subscription(s) can see, each enriched with the associated Resource
    Group and any recommendation that targets it.
    """
    accounts = _azure_accounts(db, account_id)
    if not accounts:
        return {"clusters": [], "workspaces": [], "total": 0,
                "error": "No Azure accounts registered. Add one in Settings."}

    # Pre-load recommendations that reference a databricks cluster so we can
    # attach them by cluster_id without a query per cluster.
    recs = (
        db.query(Recommendation)
        .filter(Recommendation.databricks_info.isnot(None))
        .order_by(Recommendation.created_at.desc())
        .all()
    )
    recs_by_cluster = {}
    for r in recs:
        cid = (r.databricks_info or {}).get("cluster_id")
        if cid and cid not in recs_by_cluster:
            recs_by_cluster[cid] = r

    all_clusters = []
    all_workspaces = []
    for account in accounts:
        azure = azure_service_from_account(account)
        try:
            workspaces = azure.list_databricks_workspaces()
        except Exception as e:
            logger.warning(f"list_databricks_workspaces failed for {account.display_name}: {e}")
            workspaces = []

        for ws in workspaces:
            all_workspaces.append({**ws, "subscription_id": account.account_identifier})
            if not ws.get("workspace_url"):
                continue
            try:
                clusters = azure.list_databricks_clusters(ws["workspace_url"], ws["workspace_id"])
            except Exception as e:
                logger.warning(f"list_databricks_clusters({ws.get('workspace_name')}) failed: {e}")
                clusters = []

            for c in clusters:
                rec = recs_by_cluster.get(c["cluster_id"])
                all_clusters.append({
                    **c,
                    "subscription_id": account.account_identifier,
                    "workspace_id": ws["workspace_id"],
                    "workspace_name": ws["workspace_name"],
                    "workspace_url": ws["workspace_url"],
                    "resource_group_name": ws.get("resource_group"),
                    "resource_group_id": (
                        f"/subscriptions/{account.account_identifier}/resourceGroups/{ws['resource_group']}"
                        if ws.get("resource_group") else None
                    ),
                    "recommendation": (
                        {
                            "id": rec.id,
                            "title": rec.title,
                            "status": rec.status,
                            "action_type": rec.action_type,
                            "risk_class": rec.risk_class,
                            "estimated_monthly_savings_usd": rec.estimated_monthly_savings_usd,
                        }
                        if rec else None
                    ),
                })

    return {"clusters": all_clusters, "workspaces": all_workspaces, "total": len(all_clusters)}


@router.get("/clusters/{cluster_id}")
def get_cluster(cluster_id: str, account_id: Optional[str] = None, db: Session = Depends(get_db)):
    result = list_clusters(account_id=account_id, db=db)
    for c in result.get("clusters", []):
        if c["cluster_id"] == cluster_id:
            return c
    raise HTTPException(status_code=404, detail="Cluster not found")
