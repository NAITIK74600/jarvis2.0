from langchain.tools import tool

# Lazy initialization - don't create vision agent until actually needed
_vision_agent = None

def _get_vision_agent():
    """Lazy initialization of vision agent."""
    global _vision_agent
    if _vision_agent is None:
        try:
            from core.vision import get_vision_agent
            _vision_agent = get_vision_agent()
        except Exception as e:
            print(f"Warning: Vision agent initialization failed: {e}")
            _vision_agent = False  # Mark as failed so we don't retry
    return _vision_agent if _vision_agent is not False else None

@tool
def capture_image_and_describe(query: str) -> str:
    """
    Captures an image from the webcam and uses a vision model to describe it based on the user's query.
    Use this tool to answer questions about the user's surroundings, identify objects, or describe what is in front of the camera.
    Args:
        query (str): The user's question about what the camera sees.
    """
    vision_agent = _get_vision_agent()
    if not vision_agent:
        return "Vision agent is not available. Please configure GEMINI_API_KEY or GOOGLE_API_KEY."
    
    try:
        frame = vision_agent.capture_image()
        description = vision_agent.analyze_image(frame, query)
        return description
    except Exception as e:
        return f"An error occurred while using the vision tool: {e}"
    finally:
        if vision_agent:
            vision_agent.release_camera()


@tool
def security_scan(mode: str = "full") -> str:
    """
    Performs a security scan using the camera. Detects weapons, suspicious objects, intruders, or threats.
    Use this when asked to check for weapons, do a security check, threat detection, or safety scan.
    Args:
        mode: 'weapon' for weapon-only, 'person' for person check, 'full' for complete security assessment.
    """
    vision_agent = _get_vision_agent()
    if not vision_agent:
        return "Vision/camera not available. Connect IP Webcam in Remote tab."

    try:
        frame = vision_agent.capture_image()

        if mode == 'weapon':
            prompt = (
                "SECURITY SCAN — WEAPON DETECTION MODE.\n"
                "Analyze this image carefully for ANY weapons or weapon-like objects:\n"
                "- Firearms (guns, pistols, rifles, shotguns)\n"
                "- Bladed weapons (knives, swords, machetes)\n"
                "- Blunt weapons (bats, clubs, rods)\n"
                "- Explosive devices or suspicious packages\n"
                "- Any other dangerous/threatening objects\n\n"
                "Report format:\n"
                "⚠️ THREAT LEVEL: CLEAR / LOW / MEDIUM / HIGH / CRITICAL\n"
                "🔍 Objects detected: [list]\n"
                "📍 Location in frame: [description]\n"
                "💡 Assessment: [brief analysis]\n"
                "If no weapons found, say CLEAR and describe what you see instead."
            )
        elif mode == 'person':
            prompt = (
                "SECURITY SCAN — PERSON DETECTION MODE.\n"
                "Analyze this image for people:\n"
                "- How many people are visible?\n"
                "- Are they known/unknown? Describe their appearance.\n"
                "- Are they carrying anything suspicious?\n"
                "- Body language: friendly, neutral, aggressive, suspicious?\n"
                "- Any masks, disguises, or concealed items?\n\n"
                "Report:\n"
                "👥 People count: [number]\n"
                "🔍 Description: [details]\n"
                "⚠️ Threat assessment: NONE / LOW / MEDIUM / HIGH"
            )
        else:
            prompt = (
                "FULL SECURITY ASSESSMENT.\n"
                "You are JARVIS security system. Analyze this image thoroughly:\n"
                "1. PEOPLE — count, appearance, behavior, suspicious activity\n"
                "2. WEAPONS — any firearms, knives, blunt weapons, explosives\n"
                "3. THREATS — forced entry signs, broken items, fire, smoke\n"
                "4. ENVIRONMENT — exits, obstructions, lighting conditions\n\n"
                "Report:\n"
                "⚠️ THREAT LEVEL: CLEAR / LOW / MEDIUM / HIGH / CRITICAL\n"
                "👥 People: [count and description]\n"
                "🔫 Weapons: [found/none]\n"
                "🔍 Threats: [details]\n"
                "🏠 Environment: [assessment]\n"
                "💡 Recommendation: [action to take]"
            )

        result = vision_agent.analyze_image(frame, prompt)
        # Log to web UI
        for mod_name in ('web_ui',):
            try:
                import importlib
                m = importlib.import_module(mod_name)
                log_fn = getattr(m, '_log', None)
                if log_fn:
                    log_fn(f"🔒 Security scan ({mode}): {result[:100]}...\n", "risk")
            except Exception:
                pass
        return result
    except Exception as e:
        return f"Security scan failed: {e}"
    finally:
        if vision_agent:
            vision_agent.release_camera()


def get_vision_tools():
    """Returns a list of all vision-related tools."""
    return [capture_image_and_describe, security_scan]
