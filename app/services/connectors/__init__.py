"""Modular publishing connectors for Marketing AI (WordPress, LinkedIn, and Mock)."""

from app.services.connectors.base import (
    BlogPublisherConnector,
    ConnectorAPIError,
    ConnectorAuthError,
    ConnectorConfigurationError,
    ConnectorError,
    PublishResult,
    PublishStatusResult,
    SocialPublisherConnector,
)
from app.services.connectors.factory import (
    get_blog_connector,
    get_connector_mode,
    get_social_connector,
)
from app.services.connectors.linkedin import LinkedInConnector
from app.services.connectors.mock import (
    MockBlogPublisherConnector,
    MockSocialPublisherConnector,
)
from app.services.connectors.wordpress import WordPressConnector

__all__ = [
    "BlogPublisherConnector",
    "ConnectorAPIError",
    "ConnectorAuthError",
    "ConnectorConfigurationError",
    "ConnectorError",
    "LinkedInConnector",
    "MockBlogPublisherConnector",
    "MockSocialPublisherConnector",
    "PublishResult",
    "PublishStatusResult",
    "SocialPublisherConnector",
    "WordPressConnector",
    "get_blog_connector",
    "get_connector_mode",
    "get_social_connector",
]
