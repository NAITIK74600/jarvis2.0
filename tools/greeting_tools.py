"""
Greeting tools with visual feedback on display.
Enhanced with thinking behavior for expo demonstration.
"""
from __future__ import annotations
import time
from typing import TYPE_CHECKING

try:
    from langchain_core.tools import tool
except ImportError:
    try:
        from langchain.tools import tool
    except ImportError:
        def tool(func):
            return func

if TYPE_CHECKING:
    from actuators.display import Display

# Import display
try:
    from actuators.display import display
    has_display = True
except:
    has_display = False
    display = None

# Import body language for gestures
try:
    from core.body_language import body_language_engine
    has_gestures = True
except:
    has_gestures = False
    body_language_engine = None


@tool
def greet_user(name: str = "Guest") -> str:
    """
    Greet a person by name with visual feedback on display and physical gesture.
    Shows thinking process, greeting animation, and performs namaste gesture.
    - name (str): Name of the person to greet (default: Guest)
    """
    result = []
    
    # Perform physical namaste gesture
    if has_gestures and body_language_engine:
        try:
            body_language_engine.perform_gesture("namaste", blocking=False)
            result.append("Physical namaste gesture")
        except Exception as e:
            result.append(f"Gesture unavailable: {e}")
    
    if not has_display or not display:
        return f"Namaste {name}! Welcome, Sir. " + " ".join(result)
    
    try:
        # Step 1: Show thinking
        display.clear()
        display.show_face('thinking')
        time.sleep(0.5)
        
        # Step 2: Show analyzing
        display.clear()
        display.write_text("Processing...", row=0, col=2)
        display.write_text("Recognition", row=1, col=3)
        time.sleep(0.8)
        
        # Step 3: Show greeting preparation
        display.clear()
        display.write_text("Preparing", row=0, col=3)
        display.write_text("Greeting...", row=1, col=3)
        time.sleep(0.6)
        
        # Step 4: Show happy face
        display.clear()
        display.show_face('happy')
        time.sleep(0.5)
        
        # Step 5: Display "Namaste"
        display.clear()
        display.write_text("Namaste", row=0, col=5)
        time.sleep(0.8)
        
        # Step 6: Display name
        display.clear()
        display.write_text(f"Welcome {name}!", row=0, col=1)
        display.write_text("JARVIS Ready", row=1, col=2)
        time.sleep(1.5)
        
        # Return to happy face
        display.show_face('happy')
        
        return f"Namaste {name}! I have greeted you with display animation and physical gesture."
        
    except Exception as e:
        return f"Namaste {name}! (Display error: {e})"


@tool
def welcome_gesture(_: str = "") -> str:
    """
    Perform a welcoming gesture with display animation and hand wave.
    Shows JARVIS is ready and happy to help.
    """
    result = []
    
    # Perform physical wave gesture
    if has_gestures and body_language_engine:
        try:
            body_language_engine.perform_gesture("greeting_wave", blocking=False)
            result.append("Physical wave")
        except Exception as e:
            result.append(f"Gesture unavailable: {e}")
    
    if not has_display or display is None:
        return "Welcome! JARVIS is ready to assist you. " + " ".join(result)
    
    try:
        # Step 1: Thinking
        display.show_face('thinking')
        time.sleep(0.4)
        
        # Step 2: Listening
        display.show_face('listening')
        time.sleep(0.4)
        
        # Step 3: Happy
        display.show_face('happy')
        time.sleep(0.5)
        
        # Step 4: Welcome message
        display.clear()
        display.write_text("Welcome Sir!", row=0, col=3)
        display.write_text("JARVIS Online", row=1, col=2)
        time.sleep(1.5)
        
        display.show_face('happy')
        
        return "I have performed a welcoming gesture with display and hand movement."
        
    except Exception as e:
        return f"Welcome! (Display error: {e})"


@tool
def show_thinking_process(task: str) -> str:
    """
    Display that JARVIS is thinking about a task.
    Shows the task on screen with thinking animation.
    - task (str): The task being processed
    """
    if not has_display or display is None:
        return f"Analyzing: {task}"
    
    try:
        # Show thinking face
        display.show_face('thinking')
        time.sleep(0.5)
        
        # Show task
        display.clear()
        display.write_text("Analyzing...", row=0, col=3)
        # Truncate task if too long
        task_short = task[:16] if len(task) <= 16 else task[:13] + "..."
        display.write_text(task_short, row=1, col=0)
        time.sleep(1.0)
        
        return f"Displayed thinking process for: {task}"
        
    except Exception as e:
        return f"Analyzing: {task} (Display error: {e})"
