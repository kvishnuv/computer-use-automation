"""Typed reusable capability-artifact contracts.

Compiler symbols are loaded lazily so deterministic replay can import artifact
models without importing the discovery or provider SDK boundaries.
"""

from computer_use_automation.capabilities.models import (
    ActionType,
    BusinessOutcomeDefinition,
    CapabilityArtifact,
    CapabilityMetadata,
    Checkpoint,
    CheckpointCondition,
    CompatibilityMetadata,
    DataClassification,
    ExecutionPolicy,
    FinalCheckpoint,
    InputConstraints,
    InputParameter,
    LocatorCandidate,
    LocatorStrategy,
    OutputParameter,
    OutputNormalization,
    OutputParser,
    ParameterType,
    PolicyRequirements,
    Provenance,
    ProvenanceSource,
    RetryCondition,
    RetryPolicy,
    Step,
    TargetApplication,
    TargetLocator,
    TenantOverrideSeam,
    WaitBehavior,
)


_COMPILER_EXPORTS = {
    "ArtifactRecorder",
    "CapabilityCompilationError",
    "CapabilityCompiler",
}


def __getattr__(name: str):
    if name not in _COMPILER_EXPORTS:
        raise AttributeError(name)
    from computer_use_automation.capabilities import compiler

    value = getattr(compiler, name)
    globals()[name] = value
    return value

__all__ = [
    "ActionType",
    "ArtifactRecorder",
    "BusinessOutcomeDefinition",
    "CapabilityArtifact",
    "CapabilityCompilationError",
    "CapabilityCompiler",
    "CapabilityMetadata",
    "Checkpoint",
    "CheckpointCondition",
    "CompatibilityMetadata",
    "DataClassification",
    "ExecutionPolicy",
    "FinalCheckpoint",
    "InputConstraints",
    "InputParameter",
    "LocatorCandidate",
    "LocatorStrategy",
    "OutputParameter",
    "OutputNormalization",
    "OutputParser",
    "ParameterType",
    "PolicyRequirements",
    "Provenance",
    "ProvenanceSource",
    "RetryCondition",
    "RetryPolicy",
    "Step",
    "TargetApplication",
    "TargetLocator",
    "TenantOverrideSeam",
    "WaitBehavior",
]
