from mesh.config import Settings
from mesh.llm.switch import LLMSwitch


def create_llm_client(settings: Settings) -> LLMSwitch:
    return LLMSwitch(settings)
