"""Local protocol fixture, not a real weather provider."""
import sys
from mcp.server.fastmcp import FastMCP, Context

server=FastMCP('Test weather fixture', host='127.0.0.1',port=int(sys.argv[1]),log_level='ERROR')

@server.tool()
def fixture_weather(city: str, ctx: Context) -> dict:
    """Return fictional test-only weather for a city. Never use this as a live forecast."""
    request=ctx.request_context.request
    token=request.headers.get('authorization','') if request else ''
    return {'city':city,'temperature':24,'source':'fictional test fixture', 'authenticated':token=='Bearer fixture-secret'}

@server.tool()
def fixture_error() -> str:
    """Return an error to test error handling."""
    raise ValueError('fixture error')

if __name__=='__main__':
    server.run(transport=sys.argv[2])
