from __future__ import annotations


class ProviderNotReady(RuntimeError):
    pass


class Provider:
    """Unified provider interface from the brief. Adapters must never fabricate results."""
    key = "base"
    name = "Base"

    def get_capabilities(self) -> dict: raise NotImplementedError
    def validate_configuration(self) -> dict: raise NotImplementedError
    def estimate_cost(self, request: dict) -> dict: raise NotImplementedError
    def submit_generation(self, request: dict) -> str: raise NotImplementedError
    def get_job_status(self, job_id: str) -> dict: raise NotImplementedError
    def cancel_job(self, job_id: str) -> None: raise NotImplementedError
    def retrieve_output(self, job_id: str) -> str: raise NotImplementedError

    def summary(self) -> dict:
        return {"key": self.key, "name": self.name, **self.validate_configuration(), "capabilities": self.get_capabilities()}
