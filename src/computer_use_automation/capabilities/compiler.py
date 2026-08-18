"""Normalize a successful discovery run into a deterministic capability."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from computer_use_automation.capabilities.models import (
    SCHEMA_VERSION,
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
    OutputNormalization,
    OutputParameter,
    OutputParser,
    ParameterType,
    PolicyRequirements,
    Provenance,
    ProvenanceSource,
    RetryPolicy,
    Step,
    TargetApplication,
    TargetLocator,
    TenantOverrideSeam,
    WaitBehavior,
)
from computer_use_automation.discovery.models import (
    DiscoveryAction,
    DiscoveryActionRecord,
    DiscoveryElement,
    DiscoveryEventAction,
    DiscoveryEventType,
    DiscoveryRequest,
    DiscoveryResult,
    DiscoveryState,
    DiscoveryTarget,
    DiscoveryTargetStrategy,
)
from computer_use_automation.safety import RiskClassification


_GOAL_TEMPLATE = (
    "Look up member {{member_id}} and return their current savings balance."
)
_APPLICATION = "northstar-member-services"
_VENDOR = "Synthetic Demo Vendor"
_COMPATIBLE_VERSIONS = ("local-v1",)
_OUTPUT_PATTERN = r"^USD (?P<value>-?(?:0|[1-9][0-9]*)\.[0-9]{2})$"
_ACTION_MAP = {
    DiscoveryAction.CLICK: ActionType.CLICK,
    DiscoveryAction.FILL: ActionType.FILL,
    DiscoveryAction.EXTRACT: ActionType.EXTRACT_TEXT,
}
_EVENT_ACTION_MAP = {
    DiscoveryAction.CLICK: DiscoveryEventAction.CLICK,
    DiscoveryAction.FILL: DiscoveryEventAction.FILL,
    DiscoveryAction.EXTRACT: DiscoveryEventAction.EXTRACT,
}


class CapabilityCompilationError(ValueError):
    """A discovery run cannot be safely normalized into the declared contract."""


class CapabilityCompiler:
    """Compile the deliberately narrow member-savings discovery capability."""

    def compile(
        self,
        request: DiscoveryRequest,
        result: DiscoveryResult,
        *,
        created_at: datetime | None = None,
    ) -> CapabilityArtifact:
        self._validate_successful_run(request, result)
        parameters = {
            name: str(value) for name, value in request.runtime_parameters.items()
        }
        steps = self._compile_steps(request, result, parameters)
        search_step_id = self._find_search_step_id(steps, result.action_records)
        input_parameter = self._member_id_input(parameters["member_id"])
        output_parameter = self._savings_output(result.outputs["savings_balance"])
        target = TargetApplication(
            application=_APPLICATION,
            vendor=_VENDOR,
            compatible_versions=_COMPATIBLE_VERSIONS,
        )
        overridable_steps = tuple(
            step.id for step in steps if step.target is not None
        )
        compatibility = CompatibilityMetadata(
            application=_APPLICATION,
            vendor=_VENDOR,
            compatible_versions=_COMPATIBLE_VERSIONS,
            tenant_override=TenantOverrideSeam(
                description=(
                    "A tenant may replace declared step locators without changing "
                    "the capability intent, inputs, or outputs."
                ),
                allowed_fields=("steps.target",),
                allowed_step_ids=overridable_steps,
            ),
        )
        artifact = CapabilityArtifact(
            schema_version=SCHEMA_VERSION,
            capability=CapabilityMetadata(
                id="get_member_savings_balance",
                version="0.1.0",
                description=(
                    "Look up a synthetic member in the local training application "
                    "and return the current savings balance."
                ),
                goal_template=request.goal_template,
            ),
            target=target,
            inputs=(input_parameter,),
            outputs=(output_parameter,),
            steps=steps,
            checkpoint=self._success_checkpoint(),
            known_business_outcomes=(
                self._member_not_found_outcome(search_step_id),
            ),
            provenance=Provenance(
                source=ProvenanceSource.LLM_DISCOVERY,
                discovery_run_id=result.run_id,
                created_at=created_at or datetime.now(UTC),
            ),
            compatibility=compatibility,
            policy=self._policy_requirements(request, result, steps, parameters),
        )

        # Make serialization compatibility part of compilation, not a later hope.
        return CapabilityArtifact.model_validate_json(artifact.model_dump_json())

    @staticmethod
    def _validate_successful_run(
        request: DiscoveryRequest,
        result: DiscoveryResult,
    ) -> None:
        if result.state is not DiscoveryState.COMPLETE:
            raise CapabilityCompilationError(
                "Only a COMPLETE discovery run can be compiled"
            )
        if result.safe_error is not None:
            raise CapabilityCompilationError(
                "A discovery run with an error cannot be compiled"
            )
        if request.goal_template != _GOAL_TEMPLATE:
            raise CapabilityCompilationError(
                "This compiler supports only the declared member-savings goal"
            )
        if set(request.runtime_parameters) != {"member_id"} or not isinstance(
            request.runtime_parameters["member_id"], str
        ):
            raise CapabilityCompilationError(
                "The member-savings capability requires one string member_id input"
            )
        if not result.action_records:
            raise CapabilityCompilationError(
                "Successful discovery actions are required for compilation"
            )
        if set(result.outputs) != {"savings_balance"}:
            raise CapabilityCompilationError(
                "Discovery must produce exactly the savings_balance output"
            )
        if re.fullmatch(_OUTPUT_PATTERN, result.outputs["savings_balance"]) is None:
            raise CapabilityCompilationError(
                "The discovered savings balance does not satisfy the typed output"
            )

        target = urlsplit(str(request.target_url))
        member_id = request.runtime_parameters["member_id"]
        expected_savings_url = (
            f"{target.scheme}://{target.netloc}/members/{member_id}/accounts/savings"
        )
        savings_extractions = [
            record
            for record in result.action_records
            if record.decision.action is DiscoveryAction.EXTRACT
            and record.decision.output_name == "savings_balance"
        ]
        if len(savings_extractions) != 1 or any(
            url != expected_savings_url
            for url in (
                savings_extractions[0].source_url,
                savings_extractions[0].result_url,
            )
        ):
            raise CapabilityCompilationError(
                "The savings balance must be extracted on the expected Savings "
                "Account Details route"
            )

        completion_events = [
            event
            for event in result.events
            if event.event_type is DiscoveryEventType.TERMINAL
            and event.proposed_action is DiscoveryEventAction.COMPLETE
        ]
        if (
            len(completion_events) != 1
            or completion_events[0].step != result.steps_completed
            or completion_events[0].observation_summary is None
            or completion_events[0].observation_summary.current_url
            != expected_savings_url
        ):
            raise CapabilityCompilationError(
                "Compilation requires one COMPLETE decision observed on the "
                "expected Savings Account Details route"
            )

        recorded_steps = [record.step for record in result.action_records]
        if recorded_steps != sorted(recorded_steps) or len(recorded_steps) != len(
            set(recorded_steps)
        ):
            raise CapabilityCompilationError(
                "Successful discovery actions must be uniquely ordered"
            )
        for record in result.action_records:
            expected_event_action = _EVENT_ACTION_MAP.get(record.decision.action)
            if expected_event_action is None:
                raise CapabilityCompilationError(
                    f"Discovery action {record.decision.action} is not compilable"
                )
            matching_events = (
                event
                for event in result.events
                if event.step == record.step
                and event.proposed_action is expected_event_action
                and event.action_result is not None
            )
            event = next(matching_events, None)
            if (
                event is None
                or event.policy_result is None
                or event.policy_result.classification
                is not RiskClassification.SAFE
            ):
                raise CapabilityCompilationError(
                    "Every compiled action requires a successful SAFE policy event"
                )

        navigation_events = (
            event
            for event in result.events
            if event.step == 0
            and event.proposed_action is DiscoveryEventAction.NAVIGATE
            and event.action_result is not None
        )
        navigation = next(navigation_events, None)
        if (
            navigation is None
            or navigation.policy_result is None
            or navigation.policy_result.classification is not RiskClassification.SAFE
        ):
            raise CapabilityCompilationError(
                "Compilation requires a successful SAFE initial navigation"
            )

    def _compile_steps(
        self,
        request: DiscoveryRequest,
        result: DiscoveryResult,
        parameters: dict[str, str],
    ) -> tuple[Step, ...]:
        steps: list[Step] = [
            Step(
                id="navigate_home",
                action=ActionType.NAVIGATE,
                purpose="Open the approved local synthetic banking application.",
                value_template=self._parameterize(str(request.target_url), parameters),
                execution=self._execution(
                    timeout_ms=10_000,
                    wait_for=WaitBehavior.DOM_CONTENT_LOADED,
                ),
            )
        ]
        used_ids = {steps[0].id}
        for record in result.action_records:
            action = _ACTION_MAP.get(record.decision.action)
            if action is None:
                raise CapabilityCompilationError(
                    "Unconditional discovery waits cannot be compiled into a "
                    "deterministic UI postcondition"
                )
            target = self._compile_target(record, result, parameters)
            step_id = self._unique_step_id(
                self._base_step_id(record, target),
                used_ids,
            )
            used_ids.add(step_id)
            expected_post_state = self._url_postcondition(record, parameters)
            value_template = None
            output = None
            if action is ActionType.FILL:
                assert record.decision.value is not None
                value_template = self._parameterize(
                    record.decision.value,
                    parameters,
                )
                if "{{" not in value_template:
                    raise CapabilityCompilationError(
                        "Fill values must be bound to a declared runtime input"
                    )
            elif action is ActionType.EXTRACT_TEXT:
                output = record.decision.output_name

            steps.append(
                Step(
                    id=step_id,
                    action=action,
                    purpose=self._action_purpose(record, target),
                    target=target,
                    value_template=value_template,
                    execution=self._execution(
                        timeout_ms=record.timeout_ms,
                        wait_for=(
                            WaitBehavior.VISIBLE
                            if action is ActionType.EXTRACT_TEXT
                            else WaitBehavior.ACTIONABLE
                        ),
                    ),
                    expected_post_state=expected_post_state,
                    output=output,
                )
            )
        return tuple(steps)

    def _compile_target(
        self,
        record: DiscoveryActionRecord,
        result: DiscoveryResult,
        parameters: dict[str, str],
    ) -> TargetLocator:
        if (
            record.decision.action is DiscoveryAction.EXTRACT
            and record.decision.output_name == "savings_balance"
        ):
            return TargetLocator(
                description="Current savings balance value",
                primary=LocatorCandidate(
                    strategy=LocatorStrategy.RELATIVE,
                    ancestor_role="row",
                    ancestor_name="Current balance",
                    target_role="cell",
                    ancestor_exact=False,
                    target_exact=True,
                ),
            )

        candidates: list[LocatorCandidate] = []
        if record.decision.semantic_target is not None:
            candidate = self._semantic_candidate(record.decision.semantic_target)
            if self._candidate_is_static(candidate, parameters, result.outputs):
                candidates.append(candidate)
        if record.observed_element is not None:
            candidates.extend(
                self._element_candidates(
                    record.observed_element,
                    parameters,
                    result.outputs,
                )
            )
        candidates = self._deduplicate_candidates(candidates)
        if not candidates:
            raise CapabilityCompilationError(
                "A temporary reference could not be converted to a stable locator"
            )
        return TargetLocator(
            description=self._target_description(record),
            primary=candidates[0],
            fallbacks=tuple(candidates[1:6]),
        )

    @staticmethod
    def _semantic_candidate(target: DiscoveryTarget) -> LocatorCandidate:
        if target.strategy is DiscoveryTargetStrategy.ROLE_NAME:
            return LocatorCandidate(
                strategy=LocatorStrategy.ROLE_NAME,
                role=target.role,
                name=target.name,
                exact=target.exact,
            )
        if target.strategy is DiscoveryTargetStrategy.LABEL:
            return LocatorCandidate(
                strategy=LocatorStrategy.LABEL,
                label=target.label,
                exact=target.exact,
            )
        if target.strategy is DiscoveryTargetStrategy.ATTRIBUTE:
            return LocatorCandidate(
                strategy=LocatorStrategy.ATTRIBUTE,
                attribute=target.attribute,
                value=target.value,
                tag=target.tag,
            )
        return LocatorCandidate(
            strategy=LocatorStrategy.TEXT,
            text=target.text,
            exact=target.exact,
        )

    def _element_candidates(
        self,
        element: DiscoveryElement,
        parameters: dict[str, str],
        outputs: dict[str, str],
    ) -> list[LocatorCandidate]:
        candidates: list[LocatorCandidate] = []
        if element.role and element.accessible_name:
            candidates.append(
                LocatorCandidate(
                    strategy=LocatorStrategy.ROLE_NAME,
                    role=element.role,
                    name=element.accessible_name,
                    exact=True,
                )
            )
        if element.label:
            candidates.append(
                LocatorCandidate(
                    strategy=LocatorStrategy.LABEL,
                    label=element.label,
                    exact=True,
                )
            )
        attribute_order = (
            "id",
            "name",
            *sorted(
                name
                for name in element.stable_attributes
                if name.startswith("data-")
            ),
            *sorted(
                name
                for name in element.stable_attributes
                if name.startswith("aria-")
            ),
            "href",
            "type",
            "inputmode",
            "autocomplete",
        )
        for attribute in dict.fromkeys(attribute_order):
            value = element.stable_attributes.get(attribute)
            if value:
                candidates.append(
                    LocatorCandidate(
                        strategy=LocatorStrategy.ATTRIBUTE,
                        attribute=attribute,
                        value=value,
                        tag=element.tag,
                    )
                )
        if element.text:
            candidates.append(
                LocatorCandidate(
                    strategy=LocatorStrategy.TEXT,
                    text=element.text,
                    exact=True,
                )
            )
        return [
            candidate
            for candidate in candidates
            if self._candidate_is_static(candidate, parameters, outputs)
        ]

    @staticmethod
    def _candidate_is_static(
        candidate: LocatorCandidate,
        parameters: dict[str, str],
        outputs: dict[str, str],
    ) -> bool:
        serialized = candidate.model_dump_json()
        dynamic_values = (*parameters.values(), *outputs.values())
        return not any(value and value in serialized for value in dynamic_values)

    @staticmethod
    def _deduplicate_candidates(
        candidates: list[LocatorCandidate],
    ) -> list[LocatorCandidate]:
        unique: dict[str, LocatorCandidate] = {}
        for candidate in candidates:
            unique.setdefault(candidate.model_dump_json(), candidate)
        return sorted(
            unique.values(),
            key=lambda candidate: {
                LocatorStrategy.ROLE_NAME: 1,
                LocatorStrategy.LABEL: 2,
                LocatorStrategy.ATTRIBUTE: 3,
                LocatorStrategy.TEXT: 4,
                LocatorStrategy.RELATIVE: 5,
                LocatorStrategy.CSS: 6,
            }[candidate.strategy],
        )

    @staticmethod
    def _target_description(record: DiscoveryActionRecord) -> str:
        element = record.observed_element
        if element is not None:
            name = element.accessible_name or element.label or element.text
            if name:
                return f"{name[:170]} control"
        return f"Semantic target for {record.decision.action.value.lower()} action"

    @staticmethod
    def _action_purpose(
        record: DiscoveryActionRecord,
        target: TargetLocator,
    ) -> str:
        if record.decision.action is DiscoveryAction.CLICK:
            return f"Activate the {target.description}."
        if record.decision.action is DiscoveryAction.FILL:
            return f"Fill the {target.description} with the declared runtime input."
        assert record.decision.output_name is not None
        return f"Extract the declared {record.decision.output_name} output."

    @staticmethod
    def _base_step_id(
        record: DiscoveryActionRecord,
        target: TargetLocator,
    ) -> str:
        if record.decision.action is DiscoveryAction.EXTRACT:
            raw = f"extract_{record.decision.output_name}"
        else:
            raw = f"{record.decision.action.value.lower()}_{target.description}"
        normalized = re.sub(r"[^a-z0-9]+", "_", raw.casefold()).strip("_")
        return normalized[:64].rstrip("_")

    @staticmethod
    def _unique_step_id(base: str, used: set[str]) -> str:
        candidate = base
        suffix = 2
        while candidate in used:
            ending = f"_{suffix}"
            candidate = f"{base[:64 - len(ending)].rstrip('_')}{ending}"
            suffix += 1
        return candidate

    @staticmethod
    def _url_postcondition(
        record: DiscoveryActionRecord,
        parameters: dict[str, str],
    ) -> Checkpoint | None:
        if record.result_url == record.source_url:
            return None
        parsed = urlsplit(record.result_url)
        if parsed.scheme not in {"http", "https"} or parsed.query or parsed.fragment:
            return None
        return Checkpoint(
            description="The action reached the expected local application route.",
            condition=CheckpointCondition.URL_EQUALS,
            expected_value_template=CapabilityCompiler._parameterize(
                record.result_url,
                parameters,
            ),
        )

    @staticmethod
    def _execution(
        *,
        timeout_ms: int,
        wait_for: WaitBehavior,
    ) -> ExecutionPolicy:
        return ExecutionPolicy(
            timeout_ms=timeout_ms,
            wait_for=wait_for,
            retry=RetryPolicy(max_attempts=1, retry_on=(), backoff_ms=0),
        )

    @staticmethod
    def _parameterize(value: str, parameters: dict[str, str]) -> str:
        parameterized = value
        for name, runtime_value in sorted(
            parameters.items(),
            key=lambda item: len(item[1]),
            reverse=True,
        ):
            if runtime_value:
                parameterized = parameterized.replace(
                    runtime_value,
                    f"{{{{{name}}}}}",
                )
        return parameterized

    @staticmethod
    def _member_id_input(runtime_value: str) -> InputParameter:
        if not runtime_value.isdigit():
            raise CapabilityCompilationError(
                "The synthetic member_id discovery value must contain only digits"
            )
        length = len(runtime_value)
        return InputParameter(
            name="member_id",
            type=ParameterType.STRING,
            required=True,
            description=(
                "Synthetic member identifier supplied at replay runtime."
            ),
            data_classification=DataClassification.SYNTHETIC,
            constraints=InputConstraints(
                min_length=length,
                max_length=length,
                pattern=rf"^[0-9]{{{length}}}$",
            ),
        )

    @staticmethod
    def _savings_output(discovered_value: str) -> OutputParameter:
        if re.fullmatch(_OUTPUT_PATTERN, discovered_value) is None:
            raise CapabilityCompilationError("Savings output is not valid USD money")
        return OutputParameter(
            name="savings_balance",
            type=ParameterType.MONEY,
            description="Current synthetic savings balance from the account page.",
            data_classification=DataClassification.SYNTHETIC,
            normalization=OutputNormalization(
                parser=OutputParser.MONEY,
                pattern=_OUTPUT_PATTERN,
            ),
            currency="USD",
            decimal_places=2,
        )

    @staticmethod
    def _success_checkpoint() -> FinalCheckpoint:
        return FinalCheckpoint(
            description=(
                "Savings Account Details must be visible and the typed balance "
                "must have been extracted."
            ),
            all_of=(
                Checkpoint(
                    description="The Savings Account Details heading is visible.",
                    condition=CheckpointCondition.VISIBLE,
                    target=TargetLocator(
                        description="Savings Account Details heading",
                        primary=LocatorCandidate(
                            strategy=LocatorStrategy.ROLE_NAME,
                            role="heading",
                            name="Savings Account Details",
                            exact=True,
                        ),
                        fallbacks=(
                            LocatorCandidate(
                                strategy=LocatorStrategy.TEXT,
                                text="Savings Account Details",
                                exact=True,
                            ),
                        ),
                    ),
                ),
                Checkpoint(
                    description="The declared savings balance output is present.",
                    condition=CheckpointCondition.OUTPUT_PRESENT,
                    output_name="savings_balance",
                ),
            ),
        )

    @staticmethod
    def _member_not_found_outcome(
        search_step_id: str,
    ) -> BusinessOutcomeDefinition:
        return BusinessOutcomeDefinition(
            code="MEMBER_NOT_FOUND",
            description=(
                "The lookup completed normally but no synthetic member matched "
                "the supplied identifier."
            ),
            detect_after_step_ids=(search_step_id,),
            condition=Checkpoint(
                description="The legitimate Member Not Found heading is visible.",
                condition=CheckpointCondition.VISIBLE,
                target=TargetLocator(
                    description="Member Not Found heading",
                    primary=LocatorCandidate(
                        strategy=LocatorStrategy.ROLE_NAME,
                        role="heading",
                        name="Member Not Found",
                        exact=True,
                    ),
                    fallbacks=(
                        LocatorCandidate(
                            strategy=LocatorStrategy.TEXT,
                            text="Member Not Found",
                            exact=True,
                        ),
                    ),
                ),
            ),
        )

    @staticmethod
    def _find_search_step_id(
        steps: tuple[Step, ...],
        records: tuple[DiscoveryActionRecord, ...],
    ) -> str:
        action_steps = steps[1:]
        for step, record in zip(action_steps, records, strict=True):
            element = record.observed_element
            if (
                record.decision.action is DiscoveryAction.CLICK
                and element is not None
                and element.role == "button"
                and (element.accessible_name or "").casefold() == "search"
            ):
                return step.id
        raise CapabilityCompilationError(
            "The discovery did not contain the member-search submission action"
        )

    @staticmethod
    def _policy_requirements(
        request: DiscoveryRequest,
        result: DiscoveryResult,
        steps: tuple[Step, ...],
        parameters: dict[str, str],
    ) -> PolicyRequirements:
        target = urlsplit(str(request.target_url))
        origin = f"{target.scheme}://{target.netloc}"
        routes: list[str] = []
        urls = [
            str(request.target_url),
            *(
                url
                for record in result.action_records
                for url in (record.source_url, record.result_url)
            ),
        ]
        for url in urls:
            path = urlsplit(
                CapabilityCompiler._parameterize(url, parameters)
            ).path or "/"
            if path not in routes:
                routes.append(path)
        actions = tuple(dict.fromkeys(step.action for step in steps))
        return PolicyRequirements(
            allowed_origins=(origin,),
            allowed_route_templates=tuple(routes),
            allowed_actions=actions,
        )


class ArtifactRecorder:
    """Persist only a validated artifact and validate the bytes after reload."""

    def record(
        self,
        artifact: CapabilityArtifact,
        path: str | Path,
    ) -> CapabilityArtifact:
        destination = Path(path)
        if destination.suffix.casefold() != ".json":
            raise ValueError("Capability artifacts must use a .json file extension")
        destination.parent.mkdir(parents=True, exist_ok=True)
        validated = CapabilityArtifact.model_validate(artifact.model_dump())
        serialized = validated.model_dump_json(indent=2) + "\n"
        reloaded = CapabilityArtifact.model_validate_json(serialized)

        temporary_path: Path | None = None
        try:
            with NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=destination.parent,
                prefix=f".{destination.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary:
                temporary.write(serialized)
                temporary_path = Path(temporary.name)
            temporary_path.replace(destination)
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink()

        persisted = CapabilityArtifact.model_validate_json(destination.read_text())
        if persisted != reloaded:
            raise ValueError("Persisted artifact does not match validated serialization")
        return persisted
