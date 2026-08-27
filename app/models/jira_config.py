from sqlalchemy import Column, Integer, String, Boolean, DateTime, Text
from sqlalchemy.sql import func
from app.database import Base


class JiraConfig(Base):
    __tablename__ = 'jira_configs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    jira_url = Column(String(500), nullable=False)
    email_enc = Column(Text, nullable=True)
    api_token_enc = Column(Text, nullable=True)
    project_key = Column(String(50), nullable=True)
    enabled = Column(Boolean, default=True, nullable=False)
    last_test_status = Column(String(20), nullable=True)
    last_test_message = Column(Text, nullable=True)
    last_tested_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)
