from __future__ import annotations
"""
Behavior and Quality Agent
"""

# TODO: Implement BehaviorQualityAgent class extending BaseAgent
# TODO: Extract user stories and use cases from requirements
# TODO: Define non-functional requirements (NFRs) by categories
# TODO: Implement NFR categories: security, reliability, performance, operability
# TODO: Identify and assess risks with likelihood and impact scoring
# TODO: Extract assumptions underlying the requirements
# TODO: Define risk mitigation strategies for identified risks
# TODO: Create sequence diagram plans from use cases and workflows
# TODO: Define actors and message flows for sequence diagrams
# TODO: Normalize use cases into simple string format
# TODO: Build NFRs dictionary with category keys and requirement lists
# TODO: Normalize risks into RiskData objects with impact/likelihood (1-5 scale)
# TODO: Create diagram plan with sequences containing actors and steps
# TODO: Validate risk scores are in valid range (1-5)
# TODO: Ensure diagram sequences have proper actor and step definitions
# TODO: Handle missing or incomplete risk information gracefully
"""
Behavior and Quality Agent
"""

import logging
import re
from typing import Any, Dict, List, Optional

from .base_agent import BaseAgent
from state.models import HLDState, BehaviorData, RiskData, ProcessingStatus

logger = logging.getLogger(__name__)


class BehaviorQualityAgent(BaseAgent):
    """
    Generate use cases, NFRs, risks, and sequence diagram plans from requirements.
    - Extracts user stories / use cases
    - Categorizes NFRs into security, reliability, performance, operability
    - Identifies risks and scores them (impact, likelihood) on 1-5 scale
    - Builds sequence diagram plans (actors + steps) suitable for diagram_converter
    """

    @property
    def system_prompt(self) -> str:
        return (
            "You are a behavior and quality engineer. Given product requirements, "
            "extract user stories/use-cases, non-functional requirements (security, "
            "reliability, performance, operability), and identify risks with likelihood "
            "and impact (1-5). Return JSON with keys:\n"
            "{\n"
            ' "use_cases": ["As a user, I want ..."],\n'
            ' "nfrs": {"security": ["..."], "performance": ["..."], ...},\n'
            ' "risks": [ {"id":"R1","desc":"...","assumption":"...","mitigation":"...","impact":3,"likelihood":2} ]\n'
            "}\n"
            "If uncertain, return best-effort minimal lists (empty lists instead of null)."
        )

    def process(self, state: HLDState) -> Dict[str, Any]:
        """
        Analyze requirements text and populate behavior-related state:
          - state.behavior : BehaviorData
          - update processing status
        Returns: dict(serializable) or {'error': msg}
        """
        state.set_status("behavior_quality", "processing", "Analyzing behavior and quality")
        try:
            text = ""
            if state.extracted and getattr(state.extracted, "markdown", None):
                text = self.normalize_string(state.extracted.markdown)
            else:
                text = f"(no extracted markdown) {state.pdf_path or ''}"

            # Ask LLM for structured behavior output (prefer)
            prompt = f"{self.system_prompt}\n\n---\nRequirements Text:\n{text[:15000]}"
            llm_resp = self.call_llm(prompt)
            self.log_cost(llm_resp)

            parsed = llm_resp.parsed_json or {}
            use_cases_raw = parsed.get("use_cases") or []
            nfrs_raw = parsed.get("nfrs") or {}
            risks_raw = parsed.get("risks") or []

            # If LLM outputs are empty, fallback to heuristics
            if not use_cases_raw:
                use_cases_raw = self._heuristic_extract_use_cases(text)
            if not nfrs_raw:
                nfrs_raw = self._heuristic_extract_nfrs(text)
            if not risks_raw:
                risks_raw = self._heuristic_extract_risks(text)

            # Normalize use cases (list of strings)
            use_cases = [self.normalize_string(uc) for uc in use_cases_raw if isinstance(uc, str) and uc.strip()]
            # Fallback: if still empty, try to build from lines that start with "As a"
            if not use_cases:
                use_cases = self._heuristic_extract_use_cases(text)

            # Normalize NFRs into specific categories
            nfrs = {
                "security": [],
                "reliability": [],
                "performance": [],
                "operability": []
            }
            # Accept either dict with categories or flat list
            if isinstance(nfrs_raw, dict):
                for k in nfrs.keys():
                    entries = nfrs_raw.get(k) or nfrs_raw.get(k.capitalize()) or []
                    if isinstance(entries, list):
                        nfrs[k] = [self.normalize_string(x) for x in entries if x and str(x).strip()]
            elif isinstance(nfrs_raw, list):
                # attempt to classify each item by keyword
                for item in nfrs_raw:
                    txt = self.normalize_string(item)
                    cat = self._classify_nfr(txt)
                    nfrs[cat].append(txt)

            # Normalize risks into RiskData objects and validate scores
            risks: List[RiskData] = []
            if isinstance(risks_raw, list):
                for r in risks_raw:
                    try:
                        if isinstance(r, dict):
                            rid = self.normalize_string(r.get("id") or r.get("risk_id") or "")
                            desc = self.normalize_string(r.get("desc") or r.get("description") or r.get("risk") or "")
                            assumption = self.normalize_string(r.get("assumption") or r.get("assumptions") or "")
                            mitigation = self.normalize_string(r.get("mitigation") or r.get("mitigation_strategy") or r.get("response") or "")
                            impact = self._coerce_score(r.get("impact", 3))
                            likelihood = self._coerce_score(r.get("likelihood", 3))
                            risks.append(RiskData(id=rid or "", desc=desc or "", assumption=assumption, mitigation=mitigation, impact=impact, likelihood=likelihood))
                        elif isinstance(r, str):
                            # create minimal RiskData from string
                            risks.append(RiskData(id="", desc=self.normalize_string(r), assumption="", mitigation="", impact=3, likelihood=3))
                    except Exception as e:
                        logger.debug("Skipping malformed risk entry: %s (%s)", r, e)
                        continue

            # If still no risks identified, try to heuristically identify from text (common risk phrases)
            if not risks:
                heur_risks = self._heuristic_extract_risks(text)
                for hr in heur_risks:
                    risks.append(RiskData(
                        id=hr.get("id", ""),
                        desc=hr.get("desc", ""),
                        assumption=hr.get("assumption", ""),
                        mitigation=hr.get("mitigation", ""),
                        impact=self._coerce_score(hr.get("impact", 3)),
                        likelihood=self._coerce_score(hr.get("likelihood", 3))
                    ))

            # Build sequence diagram plans from top use cases (up to 3)
            sequences = self._build_sequence_plans(use_cases)

            # Validate risk scores (ensure 1..5)
            for r in risks:
                r.impact = self._coerce_score(r.impact)
                r.likelihood = self._coerce_score(r.likelihood)

            # Create BehaviorData object
            behavior = BehaviorData(
                use_cases=use_cases,
                nfrs=nfrs,
                risks=risks,
                diagram_plan={"sequences": sequences}
            )

            state.behavior = behavior
            state.set_status("behavior_quality", "completed", "Behavior & quality analysis completed")
            logger.info("[BehaviorQualityAgent] Completed behavior analysis.")
            return {
                "behavior": behavior.dict(),
                "sequences": sequences
            }

        except Exception as exc:
            logger.exception("BehaviorQualityAgent failed")
            state.add_error(str(exc))
            state.set_status("behavior_quality", "failed", str(exc))
            return {"error": str(exc)}

    # -----------------------
    # Heuristics & Helpers
    # -----------------------
    def _heuristic_extract_use_cases(self, text: str) -> List[str]:
        """
        Extract lines starting with 'As a' or bulleted user stories.
        """
        out: List[str] = []
        # user story pattern lines
        for m in re.finditer(r"(?im)^\s*(?:-|\*|\•)?\s*(As a [^\n]+)", text):
            uc = m.group(1).strip()
            out.append(uc)
        # fallback: look for 'User Registration' or 'Profile Setup' style headings and convert
        if not out:
            for m in re.finditer(r"(?im)^#{1,3}\s*([A-Z][A-Za-z0-9 &\-]+)\s*$", text):
                title = m.group(1).strip()
                out.append(f"As a user, I want {title.lower()} so that I can {title.lower()}.")
        # dedupe preserving order
        return list(dict.fromkeys([self.normalize_string(x) for x in out if x]))

    def _heuristic_extract_nfrs(self, text: str) -> Dict[str, List[str]]:
        """
        Look for NFR headings and categorize content under them.
        """
        categories = {"security": [], "reliability": [], "performance": [], "operability": []}
        # attempt to find sections titled with these keywords
        for cat in categories.keys():
            m = re.search(rf"(?im)^#{0,3}\s*{cat}\b.*?\n(.*?)(?:\n#|\Z)", text, flags=re.S)
            if m:
                block = m.group(1)
                lines = [ln.strip(" -•\t") for ln in block.splitlines() if ln.strip()]
                categories[cat] = [self.normalize_string(l) for l in lines if l]
        # If none found, attempt keyword-scanning to generate simple NFRs
        if not any(categories.values()):
            # security
            if re.search(r"\bOAuth|JWT|encryption|AES|TLS|MFA|OTP\b", text, flags=re.I):
                categories["security"].append("Ensure authentication and encryption best practices (OAuth/JWT, TLS, AES-256).")
            # reliability / availability
            if re.search(r"\bavailability|uptime|99.9%|failover|redundant\b", text, flags=re.I):
                categories["reliability"].append("Target 99.9% availability with redundancy and failover.")
            # performance
            if re.search(r"\bperformance|latency|response time|under \d+ minutes|\bconcurrent\b", text, flags=re.I):
                categories["performance"].append("Keep end-to-end onboarding under defined SLA (e.g., < 5 minutes).")
            # operability
            categories["operability"].append("Provide monitoring, logs, and observability for operational health.")
        return categories

    def _heuristic_extract_risks(self, text: str) -> List[Dict[str, Any]]:
        """
        Identify sentences mentioning 'risk', 'fraud', 'failure', 'drop-off', 'non-compliance' etc.
        Return list of dicts with desc/assumption/mitigation/impact/likelihood where possible.
        """
        found: List[Dict[str, Any]] = []
        # find sentences with risky keywords
        for s in re.split(r"(?<=[.!?])\s+", text):
            if re.search(r"\b(risk|fraud|drop-?off|failure|non-?compliance|mismatch|fraudulent|fraudulence)\b", s, flags=re.I):
                desc = self.normalize_string(s)
                # heuristics for impact/likelihood
                impact = 4 if re.search(r"\b(financial|critical|high impact|loss)\b", s, flags=re.I) else 3
                likelihood = 3 if re.search(r"\b(common|likely|possible|may)\b", s, flags=re.I) else 2
                # simple mitigation extraction
                mitigation = ""
                m = re.search(r"(?i)(mitigat(?:e|ion)|recommend|use|fallback|retry|audit|monitor)[\s:.-]*(.+)", s)
                if m:
                    mitigation = m.group(2).strip()
                found.append({
                    "id": "",
                    "desc": desc,
                    "assumption": "",
                    "mitigation": mitigation,
                    "impact": impact,
                    "likelihood": likelihood
                })
        return found

    def _classify_nfr(self, text: str) -> str:
        """
        Simple keyword-based NFR classification.
        """
        t = text.lower()
        if any(k in t for k in ["encrypt", "auth", "mfa", "oauth", "jwt", "privacy", "gdpr", "compliance", "secure"]):
            return "security"
        if any(k in t for k in ["uptime", "availability", "redund", "failover", "reliab", "backup"]):
            return "reliability"
        if any(k in t for k in ["latency", "response", "performance", "throughput", "concurrent", "scale"]):
            return "performance"
        return "operability"

    def _coerce_score(self, value: Optional[Any]) -> int:
        """
        Ensure a score is an int in 1..5 (default 3).
        Accepts numeric or common textual values.
        """
        try:
            if value is None:
                return 3
            if isinstance(value, (int, float)):
                v = int(round(value))
                return max(1, min(5, v))
            s = str(value).strip().lower()
            if s.isdigit():
                v = int(s)
                return max(1, min(5, v))
            # map common words
            mapping = {"low": 2, "medium": 3, "med": 3, "high": 4, "very high": 5, "critical": 5}
            for k, vv in mapping.items():
                if k in s:
                    return vv
        except Exception:
            pass
        return 3

    def _build_sequence_plans(self, use_cases: List[str]) -> List[Dict[str, Any]]:
        """
        Create simple sequence diagram plans from use cases. Each sequence:
          { "title": str, "actors": ["User","System"], "steps": [ {"from":"User","to":"System","message":"..."} ] }
        Produces up to top 3 use cases.
        """
        sequences: List[Dict[str, Any]] = []
        for uc in use_cases[:3]:
            title = uc if len(uc) < 80 else uc[:77] + "..."
            # naive actor detection
            actors = []
            if re.search(r"\bcustomer|user|applicant|app user\b", uc, flags=re.I):
                actors.append("User")
            actors.append("System")
            steps = []
            # Try to extract short verbs/phrases for messages
            # e.g., "As a new customer, I want to sign up with my mobile number so that I can quickly start the onboarding process."
            verbs = re.findall(r"\b(sign up|sign[- ]?up|upload|verify|resume|create|submit|authenticate|login|register|verify identity|upload documents)\b", uc, flags=re.I)
            if verbs:
                for v in verbs[:4]:
                    steps.append({"from": "User", "to": "System", "message": v})
            else:
                # fallback single step
                steps.append({"from": "User", "to": "System", "message": uc[:120]})
            sequences.append({"title": title, "actors": actors, "steps": steps})
        # If no use cases, add a placeholder sequence
        if not sequences:
            sequences.append({"title": "Onboarding Flow", "actors": ["User", "System"], "steps": [{"from": "User", "to": "System", "message": "start_onboarding()"}]})
        return sequences
