from fastmcp.dependencies import Depends

from agent_skills_mcp.atlas.source_reader.git import GitSourceReader

SourceReaderDep = Depends(GitSourceReader)
