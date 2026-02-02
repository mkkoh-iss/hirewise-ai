"""Base agent interface for HireWise-AI system."""
from abc import ABC, abstractmethod
from typing import Any, Dict


class BaseAgent(ABC):
    """Abstract base class for all agents in the system."""
    
    def __init__(self, name: str):
        self.name = name
    
    @abstractmethod
    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the agent's logic on input data.
        
        Args:
            input_data: Input data for the agent
            
        Returns:
            Output dictionary from the agent
        """
        pass
