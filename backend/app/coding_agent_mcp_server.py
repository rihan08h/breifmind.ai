import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from . import coding_agent
from .coding_agent import AgentWorkspace, CodeAgentError


project_id = os.getenv('BRIEFMIND_AGENT_PROJECT_ID')
if not project_id:
    raise CodeAgentError('Project workspace ID is required for the MCP file server.')

project_root = os.getenv('BRIEFMIND_AGENT_PROJECT_ROOT')
if project_root:
    coding_agent.PROJECTS_ROOT = Path(project_root)

workspace = AgentWorkspace(project_id, persist=True)
mcp = FastMCP('BriefMind Project Workspace')


@mcp.tool()
def list_project_files() -> dict:
    """List files in the current generated project workspace."""
    return {'files': workspace.list_files()}


@mcp.tool()
def read_project_file(path: str) -> dict:
    """Read a text file from the current generated project workspace."""
    return workspace.read_file(path)


@mcp.tool()
def write_project_file(path: str, content: str) -> dict:
    """Create or update a text file in the current generated project workspace."""
    return workspace.write_file(path, content)


@mcp.tool()
def delete_project_file(path: str) -> dict:
    """Delete a file from the current generated project workspace."""
    return workspace.delete_file(path)


@mcp.tool()
def search_project_files(query: str) -> dict:
    """Search filenames and contents inside the current generated project workspace."""
    return workspace.search_files(query)


@mcp.resource('workspace://files')
def resource_workspace_files() -> str:
    return '\n'.join(workspace.list_files())


@mcp.resource('workspace://files/{path}')
def resource_workspace_file(path: str) -> str:
    result = workspace.read_file(path)
    return result.get('content') or result.get('error') or ''


if __name__ == '__main__':
    mcp.run(transport='stdio')
