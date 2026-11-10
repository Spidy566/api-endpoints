"""
---------------------------------------------------------------------------
Commit History
---------------------------------------------------------------------------
Description                              | Date       | Developer
---------------------------------------------------------------------------
Support raw string payload in schema     | 10-11-2026 | vishal
Schemas for Generic API Proxy            | 29-04-2026 | vishal
---------------------------------------------------------------------------
"""
from pydantic import BaseModel, Field
from typing import Optional, Dict, Union, Any


class ProxyAuthConfig(BaseModel):
    auth_type: Optional[str] = Field(default="none", description="'none', 'basic', or 'bearer'")
    username: Optional[str] = Field(None, description="Used for Basic Auth")
    password: Optional[str] = Field(None, description="Used for Basic Auth")
    token: Optional[str] = Field(None, description="Used for Bearer Auth")

class GenericProxyRequest(BaseModel):
    target_url: str = Field(..., description="The full URL of the third-party API endpoint")
    http_method: str = Field(default="POST", description="GET, POST, PUT, DELETE, etc.")
    auth: ProxyAuthConfig = Field(default_factory=ProxyAuthConfig, description="Optional auth helpers")
    headers: Optional[Dict[str, str]] = Field(default_factory=dict, description="Custom headers to pass")
    query_params: Optional[Dict[str, Any]] = Field(default_factory=dict, description="URL Query parameters")
    payload: Optional[Union[Dict[str, Any], str]] = Field(default=None, description="The JSON body to send")