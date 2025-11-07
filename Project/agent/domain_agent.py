from __future__ import annotations

"""
Domain and API Design Agent
"""

# TODO: Implement DomainAPIAgent class extending BaseAgent
# TODO: Analyze requirements for core business entities
# TODO: Extract entity attributes and relationships
# TODO: Design REST API endpoints based on requirements
# TODO: Define API request and response schemas
# TODO: Create database schema suggestions from entities
# TODO: Generate Mermaid-compatible class diagram plan
# TODO: Extract entity relationships in Mermaid format (A --> B : uses)
# TODO: Normalize domain entities into EntityData objects with name and attributes
# TODO: Normalize API specifications into APIData objects with request/response
# TODO: Build diagram plan with classes and relationships references
# TODO: Handle entity cardinality and relationship types
# TODO: Validate that entities have meaningful attributes (≥3)
# TODO: Ensure API specs have both request and response schemas
# TODO: Create DomainData object aggregating entities, APIs, and diagram plan
# TODO: Handle cases where requirements are incomplete or ambiguous
"""
Domain and API Design Agent
"""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from .base_agent import BaseAgent
from state.models import (
    HLDState,
    EntityData,
    APIData,
    DomainData,
    ProcessingStatus,
)

logger = logging.getLogger(__name__)


class DomainAPIAgent(BaseAgent):
    """
    Analyze requirements to produce:
      - Domain entities (name + attributes)
      - API specifications (endpoints, request/response schemas)
      - Database schema suggestions
      - Mermaid-compatible class diagram plan

    Strategy:
      1. Prefer structured output from the LLM (JSON with entities + apis)
      2. If no valid structured output, use heuristics to extract entities & attributes
      3. Validate and enrich entities (ensure meaningful attributes)
      4. Generate API specs using entities & use-cases
      5. Build a diagram_plan dict compatible with utils/diagram_converter.diagr am_plan_to_text
    """

    @property
    def system_prompt(self) -> str:
        return (
            "You are a system architect assistant. Given product requirements text, "
            "identify domain entities, their attributes, relationships, and propose REST API "
            "endpoints with request/response schemas. Return JSON with keys:\n"
            "{\n"
            '  "entities": [ { "name": "User", "attributes": ["id","email","created_at"] }, ... ],\n'
            '  "relationships": [ { "from":"User","to":"Account","type":"aggregation","label":"owns"} ],\n'
            '  "apis": [ { "name": "/accounts", "description":"create account", "request": {"email":"string"}, "response": {"account_id":"string"} } ]\n'
            "}\n"
            "If uncertain, return best-effort minimal structures (empty lists rather than null)."
        )

    # -----------------------
    # Public processing entry
    # -----------------------
    def process(self, state: HLDState) -> Dict[str, Any]:
        state.set_status("domain_api_design", "processing", "Designing domain model and APIs")
        try:
            src_text = ""
            if state.extracted and getattr(state.extracted, "markdown", None):
                src_text = state.extracted.markdown
            else:
                src_text = f"(no extracted markdown available) {state.pdf_path or ''}"

            # Ask LLM for structured domain + api JSON (prefer)
            prompt = f"{self.system_prompt}\n\n---\nRequirements Text:\n{src_text[:15000]}"
            llm_resp = self.call_llm(prompt)
            self.log_cost(llm_resp)

            parsed = llm_resp.parsed_json or {}

            entities_raw = parsed.get("entities") or []
            relationships_raw = parsed.get("relationships") or []
            apis_raw = parsed.get("apis") or []

            # If LLM didn't return structured results, use heuristics
            if not entities_raw and not apis_raw:
                logger.debug("LLM returned no structured domain/apis; using heuristics.")
                entities_raw = self._heuristic_extract_entities(src_text)
                apis_raw = self._heuristic_design_apis(entities_raw, src_text)
                relationships_raw = self._heuristic_extract_relationships(src_text, entities_raw)

            # Normalize entities
            entities: List[EntityData] = []
            for e in entities_raw:
                try:
                    if isinstance(e, dict):
                        name = self.normalize_string(e.get("name") or e.get("entity") or "Entity")
                        attrs = []
                        raw_attrs = e.get("attributes") or e.get("fields") or []
                        if isinstance(raw_attrs, list):
                            attrs = [self.normalize_string(a) for a in raw_attrs if a and str(a).strip()]
                        elif isinstance(raw_attrs, str):
                            attrs = [self.normalize_string(x) for x in re.split(r"[,\n;|]+", raw_attrs) if x.strip()]
                        # Enforce minimum attribute count (attempt to synthesize if <3)
                        if len(attrs) < 3:
                            attrs = self._enrich_attributes(name, attrs)
                        entities.append(EntityData(name=name or "Entity", attributes=attrs))
                except Exception as ex:
                    logger.debug("Skipping malformed entity: %s (%s)", e, ex)
                    continue

            # Validate entities list
            if not entities:
                # fallback single placeholder entity
                entities = [EntityData(name="Placeholder", attributes=["id", "name", "description"])]

            # Normalize APIs
            apis: List[APIData] = []
            for a in apis_raw:
                try:
                    if isinstance(a, dict):
                        name = self.normalize_string(a.get("name") or a.get("endpoint") or "/unnamed")
                        description = self.normalize_string(a.get("description") or a.get("purpose") or "")
                        request = {}
                        response = {}
                        if isinstance(a.get("request"), dict):
                            request = {self.normalize_string(k): self.normalize_string(v) for k, v in a.get("request").items()}
                        if isinstance(a.get("response"), dict):
                            response = {self.normalize_string(k): self.normalize_string(v) for k, v in a.get("response").items()}
                        # Ensure both request and response have something
                        request, response = self._ensure_request_response(request, response, entities)
                        apis.append(APIData(name=name, description=description, request=request, response=response))
                except Exception as ex:
                    logger.debug("Skipping malformed API spec: %s (%s)", a, ex)
                    continue

            # If LLM didn't provide APIs, design them automatically
            if not apis:
                apis = self._heuristic_design_apis(entities, src_text)

            # Build diagram plan compatible with diagram_converter
            diagram_plan = self._build_diagram_plan(entities, relationships_raw)

            # Database suggestions
            db_suggestions = self._generate_db_suggestions(entities)

            domain = DomainData(
                entities=entities,
                apis=apis,
                diagram_plan=diagram_plan
            )

            # attach to state
            state.domain = domain
            # store db suggestions in meta for downstream (not formal model)
            if hasattr(state, "extracted") and state.extracted and hasattr(state.extracted, "meta"):
                state.extracted.meta["db_suggestions"] = db_suggestions
            state.set_status("domain_api_design", "completed", "Domain & API design completed")
            logger.info("[DomainAPIAgent] Domain design complete.")
            return {"domain": domain.dict(), "diagram_plan": diagram_plan, "db_suggestions": db_suggestions}

        except Exception as exc:
            logger.exception("DomainAPIAgent failed")
            state.add_error(str(exc))
            state.set_status("domain_api_design", "failed", str(exc))
            return {"error": str(exc)}

    # -----------------------
    # Heuristics & Helpers
    # -----------------------
    def _heuristic_extract_entities(self, text: str) -> List[Dict[str, Any]]:
        """
        Attempt to extract entities from the text using headings and list patterns.
        Returns a list of dicts: { "name": str, "attributes": [str,...] }
        """
        entities: List[Dict[str, Any]] = []

        # Look for sections likely describing entities (e.g., "Profile", "Account", "Customer")
        # Heuristic: headings with singular nouns
        for m in re.finditer(r"(?im)^#{1,3}\s*([A-Z][A-Za-z0-9 &\-]+)\s*$", text):
            title = m.group(1).strip()
            # capture a short block after heading for attributes list
            block_start = m.end()
            block = text[block_start:block_start + 800]
            attrs = []
            # find lines like "- id, email, created_at" or "attributes: id, email"
            list_matches = re.findall(r"[-•]\s*([A-Za-z0-9 _\-/]+(?:, *[A-Za-z0-9 _\-/]+)*)", block)
            for lm in list_matches:
                for part in re.split(r"[,\n;|]+", lm):
                    if part.strip():
                        attrs.append(self.normalize_string(part))
            # fallback: look for inline "fields: a, b, c"
            fm = re.search(r"(?i)(fields|attributes)\s*[:\-]\s*([A-Za-z0-9_,\s\-]+)", block)
            if fm:
                for part in re.split(r"[,\n;|]+", fm.group(2)):
                    if part.strip():
                        attrs.append(self.normalize_string(part))
            if title and (attrs or len(entities) < 6):
                entities.append({"name": title, "attributes": attrs})
        # If nothing found, search for common nouns in requirements (Account, Profile, Document, KYC)
        if not entities:
            candidates = ["Customer", "Account", "Profile", "Document", "Session", "Transaction", "KYC", "Identity"]
            for c in candidates:
                if re.search(rf"\b{c}\b", text, flags=re.I):
                    entities.append({"name": c, "attributes": ["id", "status", "created_at"]})
        return entities

    def _heuristic_extract_relationships(self, text: str, entities: List[Dict]) -> List[Dict[str, Any]]:
        """
        Very light-weight extraction of relationships: look for words like 'owns', 'has', 'belongs to'.
        Returns relationships as dicts compatible with diagram_plan.
        """
        rels: List[Dict[str, Any]] = []
        names = [e["name"] for e in entities if e.get("name")]
        for a in names:
            for b in names:
                if a == b:
                    continue
                # search "A owns B" or "B belongs to A"
                if re.search(rf"\b{a}\b.*\b(owns|owns the|has)\b.*\b{b}\b", text, flags=re.I):
                    rels.append({"from": a, "to": b, "type": "aggregation"})
                if re.search(rf"\b{b}\b.*\b(belongs to|owned by)\b.*\b{a}\b", text, flags=re.I):
                    rels.append({"from": a, "to": b, "type": "association"})
        return rels

    def _enrich_attributes(self, entity_name: str, existing: List[str]) -> List[str]:
        """
        Ensure an entity has at least three sensible attributes.
        If insufficient, synthesize common fields.
        """
        attrs = list(existing or [])
        defaults = ["id", "created_at", "updated_at", "status", "name", "email"]
        for d in defaults:
            if d not in attrs:
                attrs.append(d)
            if len(attrs) >= 3:
                break
        return attrs

    def _ensure_request_response(self, req: Dict[str, str], resp: Dict[str, str], entities: List[EntityData]) -> Tuple[Dict[str, str], Dict[str, str]]:
        """
        Ensure request and response schemas are non-empty and sensible.
        If empty, infer from first entity.
        """
        if req and resp:
            return req, resp
        # pick primary entity to infer
        primary = entities[0] if entities else None
        if primary:
            # infer simple request/response
            if not req:
                # for create endpoints, require minimal fields
                req = {a: "string" for a in (primary.attributes[:3] if primary.attributes else ["id", "name", "email"])}
            if not resp:
                resp = {"id": "string", **({a: "string" for a in (primary.attributes[:3] if primary.attributes else [])})}
        else:
            if not req:
                req = {"payload": "object"}
            if not resp:
                resp = {"result": "object"}
        return req, resp

    def _heuristic_design_apis(self, entities_input: List[Dict] | List[EntityData], text: str) -> List[APIData]:
        """
        Build REST-style API surface from entities.
        Produces CRUD endpoints for main entities and some domain-specific endpoints.
        """
        apis: List[APIData] = []
        # normalize to entity names + attributes
        normalized = []
        for e in entities_input:
            if isinstance(e, dict):
                name = self.normalize_string(e.get("name") or "entity")
                attrs = [self.normalize_string(a) for a in (e.get("attributes") or [])]
            else:
                name = e.name
                attrs = e.attributes
            normalized.append((name, attrs))

        for name, attrs in normalized[:6]:
            base_path = f"/{name.lower()}s".replace(" ", "-")
            # create (POST), retrieve (GET), update (PUT), delete (DELETE)
            create_req = {a: "string" for a in attrs[:3] or ["name"]}
            create_resp = {"id": "string", **{a: "string" for a in attrs[:2]}}
            apis.append(APIData(name=f"{base_path}", description=f"Create {name}", request=create_req, response=create_resp))
            apis.append(APIData(name=f"{base_path}/{{id}}", description=f"Get {name} by id", request={}, response={"id": "string", **{a: "string" for a in attrs[:3]}}))

        # domain-specific heuristics: e.g., KYC verify endpoint if KYC/Identity present
        if re.search(r"\bKYC\b|\bidentity verification\b", text, flags=re.I):
            apis.append(APIData(name="/kyc/verify", description="Submit documents for KYC verification", request={"customer_id": "string", "documents": "array"}, response={"verification_status": "string"}))

        return apis

    def _build_diagram_plan(self, entities: List[EntityData], relationships_raw: Any) -> Dict[str, Any]:
        """
        Build a diagram_plan dict suitable for utils/diagram_converter.diagram_plan_to_text
        Structure:
          { "class": { "nodes": [ {name, attributes}, ... ], "relations": [ {from,to,type,label}, ... ] },
            "sequences": [...] }
        """
        nodes = []
        for e in entities:
            nodes.append({"name": e.name, "attributes": e.attributes})

        rels = []
        # accept either list of dicts or simple strings in relationships_raw
        if isinstance(relationships_raw, list):
            for r in relationships_raw:
                if isinstance(r, dict):
                    frm = r.get("from") or r.get("source") or r.get("a")
                    to = r.get("to") or r.get("target") or r.get("b")
                    rtype = r.get("type") or r.get("relation") or "association"
                    label = r.get("label") or ""
                    if frm and to:
                        rels.append({"from": frm, "to": to, "type": rtype, "label": label})
                elif isinstance(r, str):
                    # try simple "A -> B : label" parse
                    s = r.strip()
                    parts = re.split(r"\s*[:]\s*", s, maxsplit=1)
                    relation_part = parts[0]
                    label = parts[1] if len(parts) > 1 else ""
                    arrow_match = re.search(r"([A-Za-z0-9_]+)\s*[-=\.]*[>\-]+\s*([A-Za-z0-9_]+)", relation_part)
                    if arrow_match:
                        rels.append({"from": arrow_match.group(1), "to": arrow_match.group(2), "type": "association", "label": label})
        return {"class": {"nodes": nodes, "relations": rels}, "sequences": []}

    def _generate_db_suggestions(self, entities: List[EntityData]) -> Dict[str, Any]:
        """
        Produce a simple DB schema suggestion list: table name, columns with types, indexes.
        """
        suggestions = {}
        for e in entities:
            cols = {}
            for a in e.attributes:
                # simple heuristic: fields containing "id" -> UUID, amount->decimal, created_at->timestamp, email->string, default->string
                key = a.lower()
                if "id" in key and key != "id":
                    cols[a] = "string /* uuid */"
                elif "amount" in key or "balance" in key or "money" in key:
                    cols[a] = "decimal"
                elif "created" in key or "updated" in key or "timestamp" in key:
                    cols[a] = "timestamp"
                elif "email" in key:
                    cols[a] = "string /* email */"
                else:
                    cols[a] = "string"
            # ensure primary key
            if "id" not in cols:
                cols = {"id": "uuid PRIMARY KEY", **cols}
            suggestions[e.name] = {"table": e.name.lower() + "s", "columns": cols, "indexes": ["id"]}
        return suggestions
