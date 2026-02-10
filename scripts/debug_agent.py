from services.job_requirement.agent import JobRequirementAgent
from shared.schemas import JobDescription
from services.job_requirement.prompt_templates import build_prompt

agent = JobRequirementAgent()
jd = JobDescription(title='Senior Python Developer', description='Must have: Python, AWS. Preferred: Kubernetes, Docker')
prompt = build_prompt(jd.title, jd.description, agent.prompt_config.model_dump())
print('PROMPT:\n', prompt)
print('\nHEURISTIC OUTPUT:\n', agent._heuristic_parse(prompt))
