"""Render repeated tool calls without assuming a particular agent or tool schema."""
import json


def cell(value, limit=90):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    text = str(value).replace('\r', ' ').replace('\n', ' ').replace('|', '\\|')
    return text[:limit - 1] + '…' if len(text) > limit else text


def item_label(item, position):
    if isinstance(item, dict):
        for preferred in ('name', 'title', 'label', 'id'):
            for key, value in item.items():
                if isinstance(key, str) and key.casefold() == preferred and isinstance(value, (str, int)):
                    return cell(value, 120)
    return f'Item {position + 1}'


def render_fanout(results, item_field='', notes=()):
    """Present source records and tool outputs in source order, including failures."""
    completed = [response.tool_data for _, response in results if response.status == 'completed']
    show_input = bool(item_field) or any(not isinstance(item, dict) for item, _ in results)
    if completed and all(isinstance(data, dict) for data in completed):
        keys = list(dict.fromkeys(key for data in completed for key in data))
        compact = len(keys) > 6
        columns = ['Result'] if compact else keys
        headers = ['Item', *(['Input'] if show_input else []), *columns, 'Status']
        lines = ['| ' + ' | '.join(headers) + ' |', '| ' + ' | '.join('---' for _ in headers) + ' |']
        for position, (item, response) in enumerate(results):
            source = item.get(item_field) if item_field and isinstance(item, dict) else item
            if response.status == 'completed':
                values = [response.tool_data] if compact else [response.tool_data.get(key, '') for key in columns]
            else:
                values = [''] * len(columns)
            row = [item_label(item, position), *([cell(source)] if show_input else []),
                   *(cell(value) for value in values),
                   response.status.replace('_', ' ')]
            lines.append('| ' + ' | '.join(row) + ' |')
    else:
        lines = []
        for position, (item, response) in enumerate(results):
            lines.append(f"{position + 1}. **{item_label(item, position)}** — "
                         f"{cell(response.message, 500)}")
    for note in dict.fromkeys(note.strip() for note in notes if note.strip()):
        lines.append(f'\nSource note: {note}')
    return '\n'.join(lines)
