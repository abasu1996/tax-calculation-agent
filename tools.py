from decimal import Decimal, ROUND_HALF_UP
from langchain_core.tools import tool

def tax_breakdown(amount):
    value = Decimal(str(amount))
    if not value.is_finite() or value < 0 or value > Decimal('999999999999.99'):
        raise ValueError('Enter a non-negative amount below one trillion.')
    if value != value.quantize(Decimal('0.01')):
        raise ValueError('Use at most two decimal places.')
    tax = (value * Decimal('0.10')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return {'amount': f'{value:.2f}', 'tax': f'{tax:.2f}', 'total': f'{value + tax:.2f}', 'rate': '10'}

@tool(response_format='content_and_artifact')
def calculate_sap_tax(amount: str) -> tuple:
    """Calculate fixed 10% demonstration tax on an invoice amount supplied as a decimal string."""
    result = tax_breakdown(amount)
    return f"The calculated tax for the amount {result['amount']} is: {result['tax']}", result

UNSUPPORTED = "I couldn't complete this request with the enabled agents and their available tools. Check the workflow path or ask for a capability the connected tools support."

@tool
def explain_tax_rule() -> str:
    """Explain the supported fixed demonstration tax rate and rounding rule. Not legal or regional tax advice."""
    return 'The available calculation uses a fixed 10% demonstration rate. Tax is rounded half up to two decimal places and added to the invoice amount. This is not a regional tax assessment.'

@tool
def unsupported_request() -> str:
    """Decline requests that cannot be processed by the available tax tools."""
    return UNSUPPORTED

@tool
def request_invoice_amount() -> str:
    """Ask for an invoice amount when a tax calculation is requested but no valid amount is available in context."""
    return 'What is the invoice amount before tax? Enter a non-negative amount with up to two decimal places.'




@tool
def request_tool_inputs(question: str) -> str:
    """Ask a short clarification question when required external-tool inputs are missing or ambiguous."""
    return question[:500]
