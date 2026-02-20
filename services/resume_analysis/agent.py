"""Resume Analysis Agent - Distinction-Level LangGraph with OpenAI."""
import os
import json
from typing import TypedDict, List, Dict, Any, Optional
from pydantic import BaseModel, Field
from openai import AsyncOpenAI
from langgraph.graph import StateGraph, END

from shared.base import BaseAgent
from shared.schemas import CandidateProfile

# --- 1. SCHEMAS (The Forms) ---
class SkillEvidence(BaseModel):
    skill: str = Field(description="The technical skill (e.g., Python)")
    evidence_quote: str = Field(description="Exact quote from resume proving the skill")

class ExtractorOutput(BaseModel):
    skills: List[SkillEvidence]

class CriticOutput(BaseModel):
    confidence_score: float = Field(description="0.0 to 100.0 score of extraction accuracy")
    critic_feedback: str = Field(description="Explanation of why the score was given or what needs fixing")
    approved: bool = Field(description="True if evidence is solid, False if hallucinated")

# --- 2. THE CLIPBOARD (Graph State) ---
class AnalysisState(TypedDict):
    resume_text: str
    extracted_skills: List[dict]
    critic_feedback: str
    confidence_score: float
    loop_count: int

# --- 3. THE MAIN AGENT CLASS ---
class ResumeAnalysisAgent(BaseAgent):
    """Parses and analyzes candidate resumes using a Self-Reflecting LangGraph."""

    def __init__(self):
        super().__init__(name="ResumeAnalysisAgent")
        # Lazy init: client is created on first use so that OPENAI_API_KEY
        # is read after load_dotenv() has already populated os.environ.
        self._client: Optional[AsyncOpenAI] = None
        self.workflow = self._build_graph()

    def _get_client(self) -> AsyncOpenAI:
        """Return (and lazily create) the AsyncOpenAI client."""
        if self._client is None:
            api_key = os.getenv("OPENAI_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "OPENAI_API_KEY is not set. "
                    "Add it to your .env file or export it in your shell."
                )
            self._client = AsyncOpenAI(api_key=api_key)
        return self._client

    # --- TODDLER 1: THE EXTRACTOR ---
    async def extractor_node(self, state: AnalysisState):
        """Calls OpenAI to extract skills and exact quotes."""
        print(f"--> [EXTRACTOR] Reading resume... (Loop {state['loop_count']})")
        
        system_prompt = (
            "You are an Expert Technical Recruiter. Extract skills from the resume "
            "and return a JSON object with a 'skills' array.\n"
            "CRITICAL: For every skill, you MUST quote the EXACT sentence from the text as evidence."
        )
        
        # If the Critic yelled at us in the last loop, we add their feedback to the instructions!
        if state["critic_feedback"]:
            system_prompt += f"\nCRITICAL FIX PREVIOUS MISTAKE: {state['critic_feedback']}"

        response = await self._get_client().chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": state["resume_text"]}
            ],
            response_format={"type": "json_object"},
            temperature=0.0 # Deterministic!
        )
        
        # Parse the JSON response
        result = json.loads(response.choices[0].message.content)
        
        return {
            "extracted_skills": result.get("skills", []),
            "loop_count": state["loop_count"] + 1
        }

    # --- TODDLER 2: THE CRITIC ---
    async def critic_node(self, state: AnalysisState):
        """Calls OpenAI to audit the Extractor's homework."""
        print("--> [CRITIC] Auditing the evidence against hallucinations...")
        
        system_prompt = (
            "You are an AI Governance Auditor. Your job is to catch AI hallucinations.\n"
            "Look at the original resume text and the extracted skills/quotes.\n"
            "1. Did the extraction invent a quote that isn't in the text? If yes, FAIL it.\n"
            "2. Does the quote ACTUALLY prove professional competency? If it just says 'I watched a video on Python', FAIL it.\n"
            "Output a JSON object with keys: confidence_score (float 0-100), critic_feedback (string), approved (boolean)."
        )

        user_content = (
            f"ORIGINAL RESUME:\n{state['resume_text']}\n\n"
            f"EXTRACTED DATA TO AUDIT:\n{json.dumps(state['extracted_skills'])}"
        )

        response = await self._get_client().chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content}
            ],
            response_format={"type": "json_object"},
            temperature=0.0
        )
        
        audit_result = json.loads(response.choices[0].message.content)
        
        return {
            "confidence_score": audit_result.get("confidence_score", 0.0),
            "critic_feedback": audit_result.get("critic_feedback", ""),
            # We use this approved flag in the router
            "approved": audit_result.get("approved", False) 
        }

    # --- THE MANAGER: ROUTING LOGIC ---
    def routing_logic(self, state: AnalysisState):
        """Decides if the extraction is good enough to finish."""
        if state["loop_count"] >= 3:
            print("--> [MANAGER] Max loops reached. Forcing completion to save API costs.")
            return END
            
        # The routing decision is based on the Critic's 'approved' boolean
        # Note: In LangGraph class methods, we use state directly. 
        # But wait, we didn't save 'approved' to state. Let's use confidence_score!
        if state["confidence_score"] < 80.0:
            print(f"--> [MANAGER] Critic rejected (Score: {state['confidence_score']}). Sending back to Extractor.")
            return "extractor"
            
        print(f"--> [MANAGER] Audit passed! (Score: {state['confidence_score']}).")
        return END

    # --- BUILD THE GRAPH ---
    def _build_graph(self):
        workflow = StateGraph(AnalysisState)
        
        # Add nodes (pass the methods)
        workflow.add_node("extractor", self.extractor_node)
        workflow.add_node("critic", self.critic_node)
        
        workflow.set_entry_point("extractor")
        workflow.add_edge("extractor", "critic")
        
        # Add conditional routing
        workflow.add_conditional_edges("critic", self.routing_logic)
        
        return workflow.compile()

    # --- THE PUBLIC METHOD (What your API calls) ---
    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Runs the whole LangGraph process."""
        resume_text = input_data.get("resume", {}).get("content", input_data.get("text", ""))
        
        # 1. Setup the initial clipboard
        initial_state = {
            "resume_text": resume_text,
            "extracted_skills": [],
            "critic_feedback": "",
            "confidence_score": 100.0,
            "loop_count": 0
        }
        
        # 2. Run the LangGraph
        final_state = await self.workflow.ainvoke(initial_state)
        
        # 3. Return the "Glass Box" Result
        return {
            "status": "success",
            "final_skills": final_state["extracted_skills"],
            "audit_trail": {
                "loops_taken": final_state["loop_count"],
                "final_confidence": final_state["confidence_score"],
                "critic_notes": final_state["critic_feedback"]
            }
        }