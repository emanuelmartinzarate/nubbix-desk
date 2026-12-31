"""Presupuesto de una consulta: pasos (llamadas al LLM), costo y tiempo. El corte lo hace el código."""

from dataclasses import asdict, dataclass


# Lo que se aparta para el merge, que corre después de las ramas. En las trazas de docs/traces/ tarda 1,6 y 1,9 s:
# alcanza para una respuesta cinco veces más lenta, o para un reintento.
MERGE_RESERVE_S = 10.0


@dataclass(frozen=True)
class Limits:
    max_steps: int
    max_cost_usd: float
    max_seconds: float


class BudgetExceeded(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason  # max_pasos | max_costo | max_tiempo


class Budget:
    def __init__(self, limits: Limits, steps: int = 0, cost_usd: float = 0.0, elapsed_s: float = 0.0):
        self.limits = limits
        self.steps = steps
        self.cost_usd = cost_usd
        self.elapsed_s = elapsed_s

    @property
    def remaining_s(self) -> float:
        return max(0.0, self.limits.max_seconds - self.elapsed_s)

    def check(self) -> None:
        if self.steps >= self.limits.max_steps:
            raise BudgetExceeded("max_pasos")
        if self.cost_usd >= self.limits.max_cost_usd:
            raise BudgetExceeded("max_costo")
        if self.elapsed_s >= self.limits.max_seconds:
            raise BudgetExceeded("max_tiempo")

    def add(self, cost_usd: float, elapsed_s: float, steps: int = 1) -> None:
        self.cost_usd += cost_usd
        self.elapsed_s += elapsed_s
        self.steps += steps

    def remaining(self) -> Limits:
        """Todo lo que queda, para una única rama: no hay merge que reservar."""
        return Limits(
            max_steps=max(0, self.limits.max_steps - self.steps),
            max_cost_usd=max(0.0, self.limits.max_cost_usd - self.cost_usd),
            max_seconds=self.remaining_s,
        )

    def split(self, n: int, *, parallel: bool = True) -> Limits:
        """Límites de cada una de n ramas, reservando lo necesario para el merge.

        Pasos: se aparta uno para el merge. Costo: se aparta una parte igual a la de cada rama.
        Tiempo: se aparta MERGE_RESERVE_S, o una parte igual a la de cada rama si queda poco. En paralelo corren
        a la vez y cada una tiene todo el resto; en secuencia se reparte.
        """
        left = self.remaining()
        seconds = left.max_seconds - min(MERGE_RESERVE_S, left.max_seconds / (n + 1))
        return Limits(
            max_steps=max(0, left.max_steps - 1) // n,
            max_cost_usd=left.max_cost_usd / (n + 1),
            max_seconds=seconds if parallel else seconds / n,
        )

    def to_dict(self) -> dict:
        return {
            "limits": asdict(self.limits), "steps": self.steps,
            "cost_usd": self.cost_usd, "elapsed_s": self.elapsed_s,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Budget":
        return cls(Limits(**d["limits"]), d["steps"], d["cost_usd"], d["elapsed_s"])
