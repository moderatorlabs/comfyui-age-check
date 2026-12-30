from .age_check import AgeCheck

NODE_CLASS_MAPPINGS = {"ModeratorLabsAgeCheck": AgeCheck}
NODE_DISPLAY_NAME_MAPPINGS = {"ModeratorLabsAgeCheck": "Age Check (Moderator Labs)"}
WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
