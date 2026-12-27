"""Execute one approved tool and return display text plus reusable result data.

Local Python tools are registered here. HTTP and MCP tools use their saved
connection metadata, so new external tools need no orchestrator changes.
"""
from dataclasses import dataclass
from typing import Any, Callable

from external_runtime import execute_external_tool
from library import LibraryEntry
from tools import explain_tax_rule, tax_breakdown


@dataclass(frozen=True)
class ToolOutput:
    text: str
    data: Any


class ToolInputError(ValueError):
    """A tool needs a corrected or missing user input."""


def calculate_tax(arguments: dict, entry: LibraryEntry) -> ToolOutput:
    if set(arguments) != {'amount'} or not isinstance(arguments['amount'], str):
        raise ToolInputError('What is the invoice amount before tax? Enter a non-negative amount with up to two decimal places.')
    try:
        data = tax_breakdown(arguments['amount'])
    except (ValueError, TypeError, ArithmeticError):
        raise ToolInputError('What is the invoice amount before tax? Enter a non-negative amount with up to two decimal places.') from None
    text = (f"For an invoice of {data['amount']}, tax at {data['rate']}% is {data['tax']}. "
            f"Total including tax: {data['total']}. This uses the fixed demonstration rate.")
    return ToolOutput(text, data)


def explain_rule(arguments: dict, entry: LibraryEntry) -> ToolOutput:
    if arguments:
        raise ToolInputError('This rule explanation does not take inputs.')
    text = explain_tax_rule.invoke({})
    return ToolOutput(text, text)


def read_knowledge(arguments: dict, entry: LibraryEntry) -> ToolOutput:
    if arguments or not entry.reference_text:
        raise ToolInputError('Saved reference is unavailable for this request.')
    return ToolOutput(entry.reference_text, entry.reference_text)


LOCAL_TOOLS: dict[str, Callable[[dict, LibraryEntry], ToolOutput]] = {
    'calculate_sap_tax': calculate_tax,
    'explain_tax_rule': explain_rule,
    'read_registered_knowledge': read_knowledge,
}


async def execute_approved_tool(tool_id: str, arguments: dict, entry: LibraryEntry) -> ToolOutput:
    if tool_id in LOCAL_TOOLS:
        return LOCAL_TOOLS[tool_id](arguments, entry)
    if tool_id.startswith('ext_'):
        result = await execute_external_tool(tool_id, arguments, include_data=True)
        return ToolOutput(result.text, result.data)
    raise RuntimeError('Unknown tool')
