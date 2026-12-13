"""Generic OpenAI-Compatible Cloud AI integration (DeepSeek default)."""
from .client import CloudAIClient, DEFAULTS, blur_regions_jpeg, load_cloud_ai_config

__all__ = ['CloudAIClient', 'DEFAULTS', 'blur_regions_jpeg', 'load_cloud_ai_config']
