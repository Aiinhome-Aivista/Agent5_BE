"""Jira connector endpoints -- config, test, delete."""
from datetime import datetime
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.jira_config import JiraConfig
from app.services.crypto import encrypt, decrypt

router = APIRouter(prefix="/api/jira", tags=["jira"])


# ---------- Schemas ----------

class JiraConfigIn(BaseModel):
    jira_url: str
    email: str
    api_token: str
    project_key: Optional[str] = None


class JiraTestIn(BaseModel):
    jira_url: str
    email: str
    api_token: str


class JiraConfigOut(BaseModel):
    id: int
    jira_url: str
    email_masked: str
    project_key: Optional[str]
    enabled: bool
    last_test_status: Optional[str]
    last_test_message: Optional[str]
    last_tested_at: Optional[datetime]
    created_at: datetime

    class Config:
        from_attributes = True


# ---------- Helpers ----------

def _mask(email: Optional[str]) -> str:
    if not email:
        return ""
    parts = email.split("@")
    if len(parts) == 2:
        return parts[0][:2] + "***@" + parts[1]
    return email[:4] + "***"


def _test_jira(jira_url: str, email: str, api_token: str) -> dict:
    """Call Jira REST API to verify credentials and list available projects."""
    base_url = jira_url.rstrip("/")
    url = f"{base_url}/rest/api/3/myself"
    try:
        resp = httpx.get(url, auth=(email, api_token), timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            display_name = data.get("displayName", "")
            account_id = data.get("accountId", "")

            # Fetch projects list
            projects = []
            try:
                proj_resp = httpx.get(f"{base_url}/rest/api/3/project/search", auth=(email, api_token), timeout=10)
                if proj_resp.status_code == 200:
                    projects = [
                        {"key": p.get("key"), "name": p.get("name"), "id": p.get("id")}
                        for p in proj_resp.json().get("values", [])
                    ]
            except Exception:
                pass

            return {
                "ok": True,
                "display_name": display_name,
                "account_id": account_id,
                "projects": projects,
            }
        return {"ok": False, "error": f"HTTP {resp.status_code}: {resp.text[:200]}"}
    except httpx.ConnectError:
        return {"ok": False, "error": f"Cannot connect to {jira_url}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _create_jira_issue(
    jira_url: str,
    email: str,
    api_token: str,
    project_key: str,
    summary: str,
    description: str,
) -> dict:
    """Create a new issue in Jira."""
    base_url = jira_url.rstrip("/")
    url = f"{base_url}/rest/api/2/issue"
    payload = {
        "fields": {
            "project": {"key": project_key},
            "summary": summary[:250],
            "description": description,
            "issuetype": {"name": "Task"},
        }
    }

    try:
        resp = httpx.post(url, json=payload, auth=(email, api_token), timeout=15)
        if resp.status_code in (200, 201):
            data = resp.json()
            issue_key = data.get("key")
            issue_url = f"{base_url}/browse/{issue_key}"
            print(f"\n[JIRA CHECKPOINT] Ticket Created: Key={issue_key} | URL={issue_url}\n", flush=True)
            return {"ok": True, "issue_key": issue_key, "issue_url": issue_url}

        # If Task wasn't found or error, inspect available issue types for the project
        proj_url = f"{base_url}/rest/api/2/project/{project_key}"
        proj_resp = httpx.get(proj_url, auth=(email, api_token), timeout=10)
        if proj_resp.status_code == 200:
            proj_data = proj_resp.json()
            issue_types = proj_data.get("issueTypes", [])
            for it in issue_types:
                if not it.get("subtask", False):
                    retry_payload = {
                        "fields": {
                            "project": {"key": project_key},
                            "summary": summary[:250],
                            "description": description,
                            "issuetype": {"id": str(it.get("id"))},
                        }
                    }
                    retry_resp = httpx.post(url, json=retry_payload, auth=(email, api_token), timeout=15)
                    if retry_resp.status_code in (200, 201):
                        rdata = retry_resp.json()
                        ikey = rdata.get("key")
                        issue_url = f"{base_url}/browse/{ikey}"
                        print(f"\n[JIRA CHECKPOINT] Ticket Created (via issue type {it.get('name')}): Key={ikey} | URL={issue_url}\n", flush=True)
                        return {"ok": True, "issue_key": ikey, "issue_url": issue_url}

        return {"ok": False, "error": f"HTTP {resp.status_code}: {resp.text[:300]}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------- Routes ----------

@router.get("/config")
def get_config(db: Session = Depends(get_db)):
    """Get the current Jira configuration (credentials masked)."""
    cfg = db.query(JiraConfig).order_by(JiraConfig.id.desc()).first()
    if not cfg:
        return {"configured": False}
    return {
        "configured": True,
        "id": cfg.id,
        "jira_url": cfg.jira_url,
        "email_masked": _mask(decrypt(cfg.email_enc)),
        "project_key": cfg.project_key,
        "enabled": cfg.enabled,
        "last_test_status": cfg.last_test_status,
        "last_test_message": cfg.last_test_message,
        "last_tested_at": cfg.last_tested_at,
        "created_at": cfg.created_at,
    }


@router.post("/config")
def save_config(body: JiraConfigIn, db: Session = Depends(get_db)):
    """Save (upsert) Jira configuration with encrypted credentials."""
    cfg = db.query(JiraConfig).order_by(JiraConfig.id.desc()).first()
    if cfg:
        cfg.jira_url = body.jira_url.rstrip("/")
        cfg.email_enc = encrypt(body.email)
        cfg.api_token_enc = encrypt(body.api_token)
        cfg.project_key = body.project_key.strip().upper() if body.project_key else cfg.project_key
    else:
        cfg = JiraConfig(
            jira_url=body.jira_url.rstrip("/"),
            email_enc=encrypt(body.email),
            api_token_enc=encrypt(body.api_token),
            project_key=body.project_key.strip().upper() if body.project_key else None,
        )
        db.add(cfg)
    db.commit()
    db.refresh(cfg)
    return {"ok": True, "id": cfg.id, "jira_url": cfg.jira_url}


@router.post("/test")
def test_connection(body: JiraTestIn):
    """Test Jira credentials without saving."""
    result = _test_jira(body.jira_url, body.email, body.api_token)
    return result


@router.post("/config/{config_id}/test")
def test_saved_config(config_id: int, db: Session = Depends(get_db)):
    """Test a saved Jira configuration and persist the result."""
    cfg = db.query(JiraConfig).filter_by(id=config_id).first()
    if not cfg:
        raise HTTPException(status_code=404, detail="Jira config not found")
    email = decrypt(cfg.email_enc)
    api_token = decrypt(cfg.api_token_enc)
    result = _test_jira(cfg.jira_url, email or "", api_token or "")
    cfg.last_test_status = "ok" if result["ok"] else "error"
    cfg.last_test_message = result.get("display_name") or result.get("error")
    cfg.last_tested_at = datetime.utcnow()
    db.commit()
    return result


@router.delete("/config/{config_id}")
def delete_config(config_id: int, db: Session = Depends(get_db)):
    """Remove Jira configuration."""
    cfg = db.query(JiraConfig).filter_by(id=config_id).first()
    if not cfg:
        raise HTTPException(status_code=404, detail="Jira config not found")
    db.delete(cfg)
    db.commit()
    return {"ok": True}


@router.get("/projects")
def list_jira_projects(db: Session = Depends(get_db)):
    """Fetch all available projects from the configured Jira instance."""
    cfg = db.query(JiraConfig).order_by(JiraConfig.id.desc()).first()
    if not cfg:
        return {"configured": False, "projects": []}
    email = decrypt(cfg.email_enc)
    api_token = decrypt(cfg.api_token_enc)
    if not email or not api_token:
        return {"configured": True, "projects": [], "error": "Credentials missing"}
    
    url = f"{cfg.jira_url.rstrip('/')}/rest/api/3/project/search"
    try:
        resp = httpx.get(url, auth=(email, api_token), timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            projects = [
                {"key": p.get("key"), "name": p.get("name"), "id": p.get("id")}
                for p in data.get("values", [])
            ]
            return {"configured": True, "projects": projects}
        return {"configured": True, "projects": [], "error": f"HTTP {resp.status_code}"}
    except Exception as e:
        return {"configured": True, "projects": [], "error": str(e)}


@router.post("/anomalies/{anomaly_id}/ticket")
def raise_ticket_for_anomaly(anomaly_id: int, db: Session = Depends(get_db)):
    """Raise a Jira ticket for a detected anomaly."""
    from app.models.telemetry import AnomalyEvent

    # 1. Get Jira configuration
    cfg = db.query(JiraConfig).filter_by(enabled=True).order_by(JiraConfig.id.desc()).first()
    if not cfg:
        raise HTTPException(
            status_code=400,
            detail="Jira is not configured. Please configure your Jira connection in Settings > Integrations."
        )

    if not cfg.project_key:
        raise HTTPException(
            status_code=400,
            detail="Jira Default Project Key is not set. Please update your Jira configuration in Settings."
        )

    # 2. Get the anomaly
    anomaly = db.query(AnomalyEvent).filter_by(id=anomaly_id).first()
    if not anomaly:
        raise HTTPException(status_code=404, detail="Anomaly event not found")

    # If already raised, return existing ticket
    if anomaly.jira_issue_key:
        return {
            "ok": True,
            "issue_key": anomaly.jira_issue_key,
            "issue_url": anomaly.jira_issue_url,
            "already_raised": True,
        }

    email = decrypt(cfg.email_enc)
    api_token = decrypt(cfg.api_token_enc)
    if not email or not api_token:
        raise HTTPException(status_code=400, detail="Jira credentials could not be decrypted.")

    summary = f"[{anomaly.severity.upper()}] {anomaly.title or anomaly.anomaly_type} - {anomaly.resource_id or anomaly.account_id}"

    description_lines = [
        f"h3. Optimization Platform - Anomaly Alert",
        f"*Anomaly Type:* {anomaly.anomaly_type}",
        f"*Severity:* {anomaly.severity}",
        f"*Cloud Provider:* {anomaly.provider.upper() if anomaly.provider else 'N/A'}",
        f"*Account ID:* {anomaly.account_id}",
        f"*Resource ID:* {anomaly.resource_id or 'N/A'}",
        f"*Resource Type:* {anomaly.resource_type or 'N/A'}",
        f"*Metric Value:* {anomaly.metric_value if anomaly.metric_value is not None else 'N/A'}",
        f"*Baseline Value:* {anomaly.baseline_value if anomaly.baseline_value is not None else 'N/A'}",
        f"*Deviation:* {f'{anomaly.deviation_pct:.1f}%' if anomaly.deviation_pct is not None else 'N/A'}",
        f"*Detected At:* {anomaly.detected_at.strftime('%Y-%m-%d %H:%M:%S UTC') if anomaly.detected_at else 'N/A'}",
        "",
        f"h4. Description / Details",
        f"{anomaly.description or 'No additional description provided.'}",
    ]
    description = "\n".join(description_lines)

    res = _create_jira_issue(
        jira_url=cfg.jira_url,
        email=email,
        api_token=api_token,
        project_key=cfg.project_key,
        summary=summary,
        description=description,
    )

    if not res.get("ok"):
        raise HTTPException(status_code=502, detail=f"Failed to create Jira issue: {res.get('error')}")

    # Persist ticket info
    anomaly.jira_issue_key = res["issue_key"]
    anomaly.jira_issue_url = res["issue_url"]
    db.commit()

    # CHECKPOINT: Print clearly to terminal
    print("\n" + "=" * 64, flush=True)
    print(f"🎯 [JIRA CHECKPOINT] Ticket Created Successfully!", flush=True)
    print(f"   ► Ticket ID / Key : {res['issue_key']}", flush=True)
    print(f"   ► Ticket URL      : {res['issue_url']}", flush=True)
    print(f"   ► Anomaly ID      : {anomaly.id}", flush=True)
    print(f"   ► Anomaly Type    : {anomaly.anomaly_type}", flush=True)
    print(f"   ► Resource ID     : {anomaly.resource_id or 'N/A'}", flush=True)
    print(f"   ► Target Project  : {cfg.project_key}", flush=True)
    print("=" * 64 + "\n", flush=True)

    return {
        "ok": True,
        "issue_key": res["issue_key"],
        "issue_url": res["issue_url"],
        "already_raised": False,
    }


