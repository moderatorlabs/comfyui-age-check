from .age_check import AgeCheck
from .age_estimation import AgeEstimation

NODE_CLASS_MAPPINGS = {"ModeratorLabsAgeCheck": AgeCheck, "ModeratorLabsAgeEstimation": AgeEstimation}
NODE_DISPLAY_NAME_MAPPINGS = {
    "ModeratorLabsAgeCheck": "Age Check (Moderator Labs)",
    "ModeratorLabsAgeEstimation": "Age Estimation (Moderator Labs)",
}
WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
