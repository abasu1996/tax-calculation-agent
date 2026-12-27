"""The approved capabilities that library entries may use."""
TOOL_CATALOG = [
    {'id': 'calculate_sap_tax', 'name': 'Calculate invoice tax', 'description': 'Fixed 10% demonstration tax with decimal rounding.',
     'input_schema': {'type': 'object', 'properties': {'amount': {'type': 'string', 'description': 'Non-negative decimal invoice amount with at most two decimal places.'}}, 'required': ['amount'], 'additionalProperties': False}},
    {'id': 'explain_tax_rule', 'name': 'Explain the tax rule', 'description': 'Explain the fixed rate and rounding behavior.',
     'input_schema': {'type': 'object', 'properties': {}, 'additionalProperties': False}},
    {'id': 'read_registered_knowledge', 'name': 'Read saved reference', 'description': 'Return reference text you supply, such as a policy or FAQ. No web lookup.',
     'input_schema': {'type': 'object', 'properties': {}, 'additionalProperties': False}},
]
TOOL_IDS = {item['id'] for item in TOOL_CATALOG}


def get_tool_catalog(include_unavailable=False):
    from connections import list_external_tools
    external = list_external_tools(active_only=not include_unavailable)
    return TOOL_CATALOG + [
        {key:item[key] for key in ('id','name','description','available','source','input_schema','result_note')}
        for item in external
    ]
