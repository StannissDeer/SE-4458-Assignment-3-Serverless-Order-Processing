"""The ASL files, the error classes and the template must agree with each other."""

import inspect
import re

import errors
from conftest import ROOT

MACHINES = ("OrderProcessingStateMachine", "ReportingStateMachine")


def definition(template, name):
    return (ROOT / template["Resources"][name]["Properties"]["DefinitionUri"]).read_text(encoding="utf-8")


def test_substitutions_match(template):
    for name in MACHINES:
        used = set(re.findall(r"\$\{(\w+)\}", definition(template, name)))
        assert used == set(template["Resources"][name]["Properties"]["DefinitionSubstitutions"])


def test_custom_error_names_exist(template):
    text = definition(template, "OrderProcessingStateMachine")
    defined = {name for name, value in vars(errors).items() if inspect.isclass(value)}
    used = {name for name in re.findall(r'"(\w+Error)"', text)}
    assert used and used <= defined


def test_rule_only_matches_new_orders(template):
    pattern = template["Resources"]["NewOrderRule"]["Properties"]["EventPattern"]
    assert pattern["detail"]["bucket"]["name"] == ["IncomingOrdersBucket"]
    assert pattern["detail"]["object"]["key"] == [{"wildcard": "orders/*.json"}]
    assert "Properties" not in template["Resources"]["ReportsBucket"]  # sends no events


def test_schedule_is_off_by_default(template):
    assert template["Parameters"]["ReportScheduleState"]["Default"] == "DISABLED"
