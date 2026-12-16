"""Text helpers on the Gemini CLI, with API fallback. Media generation lives in google_media.py.

Environment requirements:
- GEMINI_API_KEY: Direct Gemini API access token (fallback when CLI unavailable).
- GOOGLE_API_KEY: Shared key for MCP media server authentication (optional).
- GOOGLE_CLOUD_PROJECT: Project identifier for Vertex AI endpoints.
- GOOGLE_APPLICATION_CREDENTIALS: Path to service account JSON for Vertex AI (optional).
- GEMINI_CLI_PATH: Override path for the `gemini` executable when not on PATH (optional).
"""

import asyncio
import json
import logging
from typing import Any, Dict, List

import google.generativeai as genai
import httpx
from google.cloud import aiplatform

from app.config import settings
from app.database import get_user_setting

logger = logging.getLogger(__name__)


def _text_models() -> List[str]:
    """Text models from the config registry, preferred first."""
    return [settings.GEMINI_FLASH_MODEL, settings.GEMINI_PRO_MODEL, settings.GEMINI_FLASH_LITE_MODEL]


def _media_models() -> List[str]:
    """Media models from the config registry."""
    return [settings.VIDEO_MODEL, settings.IMAGEN_MODEL, settings.LYRIA_MODEL]


class GeminiCLIService:
    """Service for interacting with Google Gemini via CLI and MCP tools"""

    def __init__(self):
        self.project_id = settings.GOOGLE_CLOUD_PROJECT
        self.location = settings.GOOGLE_CLOUD_LOCATION
        self.initialized = False
        self.mcp_server_url = "http://localhost:3000"  # Default MCP media server
        self._initialize_apis()

    def _get_api_key_from_user_settings(self, db_session=None, user_id=None, key_name="gemini_api_key"):
        """Get API key from user settings first, then environment variables"""
        try:
            if db_session and user_id:
                # Try to get from user settings first
                user_key = get_user_setting(db_session, user_id, key_name)
                if user_key:
                    return user_key
        except Exception as e:
            logger.warning(f"Could not get API key from user settings: {e}")

        # Fall back to environment variables
        if key_name == "gemini_api_key":
            return settings.GEMINI_API_KEY
        elif key_name == "google_api_key":
            return settings.GOOGLE_API_KEY
        elif key_name == "google_cloud_project":
            return settings.GOOGLE_CLOUD_PROJECT

        return None

    async def initialize(self, db_session=None, user_id=None):
        """Initialize Gemini CLI service with user settings"""
        try:
            # Initialize APIs
            self._initialize_apis(db_session, user_id)

            # Check if Gemini CLI is available
            cli_available = await self.check_gemini_cli_available()
            if cli_available:
                logger.info("Gemini CLI is available for enhanced functionality")
            else:
                logger.warning("Gemini CLI not available, using API fallback")

            # Check MCP server availability
            mcp_available = await self.check_mcp_server_available()
            if mcp_available:
                logger.info("MCP media server is available")
            else:
                logger.warning("MCP media server not available")

            self.initialized = True
            logger.info("Gemini CLI service initialization completed")

        except Exception as e:
            logger.error(f"Failed to initialize Gemini CLI service: {e}")
            # Continue with basic functionality

    def _initialize_apis(self, db_session=None, user_id=None):
        """Initialize Google Cloud AI Platform and Gemini APIs"""
        try:
            # Get API keys from user settings or environment
            gemini_key = self._get_api_key_from_user_settings(db_session, user_id, "gemini_api_key")
            self._get_api_key_from_user_settings(db_session, user_id, "google_api_key")
            project_id = (
                self._get_api_key_from_user_settings(db_session, user_id, "google_cloud_project") or self.project_id
            )

            # Initialize Google Cloud AI Platform
            if settings.GOOGLE_APPLICATION_CREDENTIALS:
                aiplatform.init(
                    project=project_id,
                    location=self.location,
                    credentials=settings.GOOGLE_APPLICATION_CREDENTIALS,
                )
            else:
                aiplatform.init(project=project_id, location=self.location)

            # Configure Gemini API
            if gemini_key:
                genai.configure(api_key=gemini_key)

            logger.info("APIs initialized with Google Cloud AI Platform")

        except Exception as e:
            logger.error(f"Failed to initialize APIs: {e}")
            # Continue with fallback to Gemini for text generation

    async def install_gemini_cli(self) -> bool:
        """Install Gemini CLI if not present"""
        try:
            # Check if gemini CLI is available (this could be the official Google CLI or a compatible one)
            result = await asyncio.create_subprocess_exec(
                "gemini",
                "--help",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await result.communicate()

            if result.returncode == 0:
                logger.info("Gemini CLI already available")
                return True

            # Try alternative CLI names
            for cli_name in ["gemini-cli", "google-gemini", "gemini"]:
                result = await asyncio.create_subprocess_exec(
                    cli_name,
                    "--help",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await result.communicate()

                if result.returncode == 0:
                    logger.info(f"Found Gemini CLI: {cli_name}")
                    return True

            logger.warning("Gemini CLI not found - media generation will use fallback methods")
            return False

        except Exception as e:
            logger.error(f"Error checking Gemini CLI: {e}")
            return False

    async def _call_gemini_cli_with_mcp(
        self, prompt: str, tool_name: str, params: Dict[str, Any] = None
    ) -> Dict[str, Any]:
        """Call Gemini CLI with MCP tools for media generation"""
        try:
            # Prepare the command for Gemini CLI with MCP tool
            cmd = ["gemini", prompt, "--tool", tool_name]

            if params:
                cmd.extend(["--params", json.dumps(params)])

            logger.info(f"Calling Gemini CLI with MCP tool: {' '.join(cmd)}")

            # Execute the command
            process = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )

            stdout, stderr = await process.communicate()

            if process.returncode != 0:
                logger.error(f"Gemini CLI error: {stderr.decode()}")
                raise Exception(f"Gemini CLI failed: {stderr.decode()}")

            # Parse the output
            output = stdout.decode().strip()

            try:
                # Try to parse as JSON
                return json.loads(output)
            except json.JSONDecodeError:
                # Return as text if not JSON
                return {"text": output, "raw_output": output}

        except Exception as e:
            logger.error(f"Error calling Gemini CLI with MCP: {e}")
            raise

    async def check_generation_status(self, job_id: str) -> Dict[str, Any]:
        """Check the status of a video generation job"""
        try:
            # Use MCP media service to check job status
            from .mcp_media_service import mcp_media_service

            job_status = await mcp_media_service.get_job_status(job_id)
            if job_status:
                return {
                    "status": job_status["status"],
                    "job_id": job_id,
                    "progress": job_status["progress"],
                    "message": job_status.get("message"),
                    "result": job_status.get("result"),
                }
            else:
                return {
                    "status": "not_found",
                    "job_id": job_id,
                    "progress": 0,
                    "error": "Job not found",
                }
        except Exception as e:
            logger.error(f"Error checking generation status: {e}")
            return {"status": "error", "job_id": job_id, "progress": 0, "error": str(e)}

    async def _call_gemini_cli_text(self, prompt: str, temperature: float = 0.7, max_tokens: int = 1000) -> str:
        """
        Call Gemini CLI for text generation

        Args:
            prompt: Text prompt for generation
            temperature: Creativity level
            max_tokens: Maximum tokens to generate

        Returns:
            Generated text
        """
        try:
            # Try Gemini CLI with MCP first
            result = await self._call_gemini_cli_with_mcp(
                prompt,
                "googleMediaV3.generate_text",
                {"temperature": temperature, "max_tokens": max_tokens},
            )

            if "text" in result:
                return result["text"]
            elif "raw_output" in result:
                return result["raw_output"]
            else:
                return str(result)

        except Exception as e:
            logger.error(f"Error calling Gemini CLI for text: {e}")
            raise

    async def generate_text(
        self,
        prompt: str,
        temperature: float = 0.7,
        max_tokens: int = 1000,
        db_session=None,
        user_id=None,
    ) -> str:
        """Generate text using Gemini CLI with MCP tools"""
        try:
            # Re-initialize with user settings if provided
            if db_session and user_id and not self.initialized:
                self._initialize_apis(db_session, user_id)

            # Try Gemini CLI with MCP first, then fallback to API
            try:
                response = await self._call_gemini_cli_text(prompt, temperature, max_tokens)
                return response
            except Exception as e:
                logger.warning(f"Gemini CLI with MCP failed, falling back to API: {e}")
                # Fallback to API with current model names
                try:
                    # Try the most reliable models in order
                    models_to_try = _text_models()

                    for model_name in models_to_try:
                        try:
                            model = genai.GenerativeModel(model_name)
                            response = await asyncio.to_thread(model.generate_content, prompt)
                            logger.info(f"Successfully used model: {model_name}")
                            return response.text
                        except Exception as model_error:
                            logger.warning(f"Model {model_name} failed: {model_error}")
                            continue

                    # If all models fail, provide a fallback response
                    return self._get_intelligent_fallback(prompt)

                except Exception as api_error:
                    logger.error(f"All API models failed: {api_error}")
                    return self._get_intelligent_fallback(prompt)

        except Exception as e:
            logger.error(f"Error generating text: {e}")
            # Fallback to intelligent response
            return self._get_intelligent_fallback(prompt)

    def _get_intelligent_fallback(self, prompt: str) -> str:
        """Provide intelligent fallback responses when API is unavailable"""
        prompt_lower = prompt.lower()

        # Check if this is a Creative Assistant
        if "creative assistant" in prompt_lower or ("creative" in prompt_lower and "video" in prompt_lower):
            return """✨ Hello! I'm your Creative Assistant, ready to spark your imagination! 

I'd love to help you with video ideas! Here are some exciting directions we could explore:

🎬 **Trending Video Concepts:**
• Short-form storytelling with visual impact
• Behind-the-scenes creative processes  
• Cinematic lifestyle content
• Educational content with stunning visuals

🎥 **VeoGen Features I recommend:**
• Use our AI video generation for concept testing
• Try different artistic styles and moods
• Experiment with various aspect ratios
• Create series with consistent visual themes

What type of video project are you most excited about? I'm here to help brainstorm, plan, and bring your creative vision to life! 🚀

*Note: I'm currently running in offline mode, but I'm still here to help with creative guidance!*"""

        # Technical Guide fallback
        elif "technical guide" in prompt_lower or ("technical" in prompt_lower and "help" in prompt_lower):
            return """🔧 Hello! I'm your Technical Guide, here to help with the technical aspects of your projects.

I can assist with:
• Video specifications and formats
• Optimal settings for different platforms
• Technical troubleshooting
• Workflow optimization
• AI model parameters

What technical challenge can I help you solve today?

*Note: Running in offline mode - for full technical analysis, please check your API configuration.*"""

        # Story Director fallback
        elif "story director" in prompt_lower or ("story" in prompt_lower and "narrative" in prompt_lower):
            return """🎬 Greetings! I'm your Story Director, passionate about crafting compelling narratives through visual storytelling.

I can help you with:
• Narrative structure and story arcs
• Visual storytelling techniques
• Scene planning and cinematography
• Character development
• Script enhancement

What story are you looking to tell? Let's create something that captivates your audience!

*Note: Operating in offline mode - full story analysis available with API access.*"""

        # Music Composer fallback
        elif "music composer" in prompt_lower or ("music" in prompt_lower and "composer" in prompt_lower):
            return """🎵 Hello! I'm your Music Composer, ready to help you create the perfect soundtrack for your projects.

I can assist with:
• Musical composition and arrangement
• Sound design and audio effects
• Audio-visual synchronization
• Mood and atmosphere creation
• Genre exploration

What kind of musical experience are you looking to create?

*Note: Running in offline mode - full audio composition available with API access.*"""

        # Brand Strategist fallback
        elif "brand strategist" in prompt_lower or ("brand" in prompt_lower and "marketing" in prompt_lower):
            return """📈 Hello! I'm your Brand Strategist, here to help you create compelling brand communications through video.

I can help with:
• Brand messaging and positioning
• Marketing video strategy
• Audience targeting and engagement
• Content planning and optimization
• Performance analysis

What brand story do you want to tell through video?

*Note: Operating in offline mode - full brand analysis available with API access.*"""

        # Educational Tutor fallback
        elif "educational tutor" in prompt_lower or ("educational" in prompt_lower and "content" in prompt_lower):
            return """📚 Hello! I'm your Educational Tutor, specializing in creating engaging educational content.

I can assist with:
• Educational content structure
• Learning objective alignment
• Instructional design principles
• Knowledge assessment strategies
• Engagement techniques

What educational content would you like to create?

*Note: Running in offline mode - full educational analysis available with API access.*"""

        # General fallback
        else:
            return """Hello! I'm an AI assistant ready to help you with your creative projects.

While I'm currently running in offline mode, I can still provide guidance on:
• Creative brainstorming and ideas
• Project planning and workflow
• Best practices and techniques
• General assistance and support

How can I help you today? Please let me know what you're working on!

*To enable full AI capabilities, please check the API configuration in settings.*"""

    async def check_gemini_cli_available(self) -> bool:
        """Check if Gemini CLI is available and working"""
        try:
            # Check for various possible CLI names
            for cli_name in ["gemini", "gemini-cli", "google-gemini"]:
                result = await asyncio.create_subprocess_exec(
                    cli_name,
                    "--help",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await result.communicate()

                if result.returncode == 0:
                    logger.info(f"Gemini CLI is available: {cli_name}")
                    return True

            logger.warning("Gemini CLI not found")
            return False

        except Exception as e:
            logger.warning(f"Error checking Gemini CLI availability: {e}")
            return False

    async def check_mcp_server_available(self) -> bool:
        """Check if MCP media server is available"""
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(f"{self.mcp_server_url}/health", timeout=5.0)
                if response.status_code == 200:
                    logger.info("MCP media server is available")
                    return True
                else:
                    logger.warning(f"MCP media server returned status: {response.status_code}")
                    return False
        except Exception as e:
            logger.warning(f"MCP media server not available: {e}")
            return False

    async def _call_gemini_cli_models(self) -> List[str]:
        """Call Gemini CLI to list available models"""
        try:
            # Try to get models via MCP tools
            result = await self._call_gemini_cli_with_mcp("List available models", "googleMediaV3.list_models")

            if "models" in result:
                return result["models"]
            else:
                # Fallback to the configured registry
                return _text_models() + _media_models()

        except Exception as e:
            logger.error(f"Error calling Gemini CLI for models: {e}")
            raise

    async def list_available_models(self, db_session=None, user_id=None) -> List[str]:
        """List available models using Gemini CLI with MCP tools"""
        try:
            # Re-initialize with user settings if provided
            if db_session and user_id and not self.initialized:
                self._initialize_apis(db_session, user_id)

            # Try Gemini CLI with MCP first, then fallback to API
            try:
                models = await self._call_gemini_cli_models()
                return models
            except Exception as e:
                logger.warning(f"Gemini CLI models failed, falling back to API: {e}")
                # Fallback to API
                models = genai.list_models()
                model_names = [model.name for model in models]

                # Add media generation models
                model_names.extend(_media_models())

                return model_names

        except Exception as e:
            logger.error(f"Error listing models: {e}")
            # Fallback to the configured registry
            return _text_models() + _media_models()

    async def get_model_info(self, model_name: str | None = None, db_session=None, user_id=None) -> Dict[str, Any]:
        """Get model information"""
        try:
            # Re-initialize with user settings if provided
            if db_session and user_id and not self.initialized:
                self._initialize_apis(db_session, user_id)

            model_name = model_name or settings.VIDEO_MODEL
            if model_name == settings.VIDEO_MODEL:
                return {
                    "name": model_name,
                    "description": "Google's Gemini Omni Flash video generation model",
                    "capabilities": ["video-generation"],
                    "max_duration": 15,
                    "supported_aspect_ratios": ["16:9", "9:16"],
                    "supported_formats": ["mp4"],
                }
            else:
                # Get info for other models
                models = genai.list_models()
                for model in models:
                    if model.name == model_name:
                        return {
                            "name": model.name,
                            "description": model.description,
                            "capabilities": model.supported_generation_methods,
                            "display_name": model.display_name,
                        }

                # Fallback for unknown models
                return {
                    "name": model_name,
                    "description": "Unknown model",
                    "capabilities": ["text-generation"],
                    "max_duration": 10,
                    "supported_aspect_ratios": ["16:9", "9:16", "1:1"],
                }

        except Exception as e:
            logger.error(f"Error getting model info: {e}")
            return {
                "name": model_name,
                "description": "Model information unavailable",
                "capabilities": ["text-generation"],
                "max_duration": 10,
                "supported_aspect_ratios": ["16:9", "9:16", "1:1"],
            }

    async def generate_world(self, prompt: str, duration: int = 10, db_session=None, user_id=None) -> Dict[str, Any]:
        """Generate a simulated world using Genie 3 via Gemini CLI with MCP tools"""
        try:
            logger.info(f"Generating Genie 3 world with prompt: {prompt}")

            # Re-initialize with user settings if provided
            if db_session and user_id and not self.initialized:
                self._initialize_apis(db_session, user_id)

            # Use Gemini CLI with MCP tool
            params = {"prompt": prompt, "duration": duration}

            result = await self._call_gemini_cli_with_mcp(
                f"Generate a simulated world: {prompt}",
                "googleMediaV3.generate_world",
                params,
            )

            return {
                "status": "success",
                "message": f"World generated: {prompt}",
                "world_id": result.get("world_id"),
                "preview_url": result.get("previewUrl"),
                "api_used": "gemini_cli_mcp",
            }

        except Exception as e:
            logger.error(f"Error in generate_world: {e}")
            raise


# Global service instance
gemini_service = GeminiCLIService()
