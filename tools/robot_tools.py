"""
This module provides tools for controlling the robot's physical movements.
"""

from langchain.agents import tool
from robot_command_controller import execute as execute_robot_command_impl


@tool
def execute_robot_command(command: str) -> str:
    """Execute a high-level robot command such as MOVE_FORWARD, MOVE_BACKWARD, TURN_LEFT, TURN_RIGHT, STOP."""
    try:
        return execute_robot_command_impl(command)
    except Exception as e:
        return f"An error occurred while executing command '{command}': {e}"

all_robot_tools = [
    execute_robot_command,
]
