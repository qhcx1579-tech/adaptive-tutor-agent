"""Classic binary Bayesian knowledge tracing with fixed, uncalibrated priors."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class Parameters:
    initial: float = 0.30
    transition: float = 0.10
    guess: float = 0.20
    slip: float = 0.10

    def __post_init__(self):
        if not all(isfinite(x) and 0 < x < 1 for x in
                   (self.initial, self.transition, self.guess, self.slip)):
            raise ValueError("BKT 参数必须在 0 与 1 之间")
        if self.guess + self.slip >= 1:
            raise ValueError("正确作答必须是正向知识证据")


MODEL_VERSION = "classic-independent-v1"
DEFAULT = Parameters()


def update(prior: float, correct: bool, params: Parameters = DEFAULT) -> float:
    if not isfinite(prior) or not 0 <= prior <= 1:
        raise ValueError("无效掌握概率")
    known = prior * (1 - params.slip if correct else params.slip)
    unknown = (1 - prior) * (params.guess if correct else 1 - params.guess)
    posterior = known / (known + unknown)
    return posterior + (1 - posterior) * params.transition


def replay(observations, params: Parameters = DEFAULT) -> dict:
    probability = params.initial
    count = 0
    for observation in observations:
        if observation is not None:
            probability = update(probability, bool(observation), params)
            count += 1
    return {"probability": probability if count else None, "observations": count}
