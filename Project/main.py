from __future__ import annotations
import streamlit as st
from pathlib import Path
import os
import json
import time
import asyncio
from typing import Any, Dict, List, Optional

# Import workflow factory (uses HLDWorkflow implemented earlier)
from workflow.hld_workflow import create_hld_workflow

# Utility imports (best-effort — fall back gracefully if missing)
try:
    from state.models import HLDState
except Exception:
    HLDState = None

DATA_DIR = Path(__file__).resolve().parent / "data"  # Project/data


# -----------------------
# Helpers
# -----------------------
def list_requirement_pdfs(folder: Path = DATA_DIR) -> List[Path]:
    """List PDF files in the data folder sorted by name."""
    if not folder.exists():
        return []
    return sorted([p for p in folder.iterdir() if p.suffix.lower() == ".pdf"])


def get_pdf_info(pdf_path: Path) -> Dict[str, Any]:
    """Return simple metadata about the PDF for UI display."""
    try:
        st_size = pdf_path.stat().st_size
        return {
            "name": pdf_path.name,
            "path": str(pdf_path),
            "size_kb": round(st_size / 1024, 1),
            "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(pdf_path.stat().st_mtime)),
        }
    except Exception:
        return {"name": pdf_path.name, "path": str(pdf_path), "size_kb": None, "modified": None}


def safe_load_json(path: Optional[str]) -> Optional[Dict]:
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


# -----------------------
# UI renderers (concise)
# -----------------------
def render_markdown_section(title: str, md_text: str):
    st.subheader(title)
    if md_text:
        st.markdown(md_text)
    else:
        st.info("No content available.")


def render_key_value(title: str, data: Dict):
    st.subheader(title)
    if not data:
        st.info("No data.")
        return
    for k, v in data.items():
        st.write(f"**{k}**: {v}")


def render_list_section(title: str, items: List[str]):
    st.subheader(title)
    if not items:
        st.info("No items.")
        return
    for item in items:
        st.markdown(f"- {item}")


def render_json_pretty(title: str, obj: Any):
    st.subheader(title)
    if not obj:
        st.info("No data.")
        return
    st.json(obj)


# -----------------------
# Workflow runner (streaming)
# -----------------------
def run_workflow_and_stream(pdf_path: str, workflow_type: str, config: Dict[str, Any]):
    """
    Run workflow.stream() and yield node-by-node events.
    This function must be executed synchronously from Streamlit (we use asyncio.run).
    """
    wf = create_hld_workflow(workflow_type)

    # Input object can be a dict
    input_data = {"pdf_path": pdf_path, "config": config}

    # Use asyncio to consume the async generator
    async def _consume():
        events = []
        async for event in wf.stream(input_data):
            events.append(event)
        return events

    try:
        events = asyncio.run(_consume())
        return events
    except Exception as e:
        return [{"type": "error", "message": str(e)}]


# -----------------------
# Main Streamlit App
# -----------------------
def main():
    st.set_page_config(page_title="DesignMind GenAI — HLD Generator", layout="wide")
    st.title("DesignMind GenAI — HLD Generator")

    # Sidebar: configuration
    st.sidebar.header("Configuration")
    workflow_type = st.sidebar.selectbox("Workflow type", ["sequential", "parallel", "conditional"])
    render_images = st.sidebar.checkbox("Render diagrams to images", value=True)
    image_format = st.sidebar.selectbox("Image format", ["svg", "png"], index=0)
    renderer = st.sidebar.selectbox("Renderer", ["kroki", "mmdc"], index=1)
    theme = st.sidebar.selectbox("Diagram theme", ["default", "neutral", "dark"], index=0)

    config = {
        "render_images": render_images,
        "image_format": image_format,
        "renderer": renderer,
        "theme": theme,
    }

    tabs = st.tabs(["HLD Generation", "ML Training", "Quality Prediction"])

    # -------------------------
    # Tab 1: HLD Generation
    # -------------------------
    with tabs[0]:
        st.header("HLD Generation")
        pdfs = list_requirement_pdfs()
        if not pdfs:
            st.warning("No requirement PDFs found in data/ — place PDFs in the data/ folder.")
            return

        pdf_names = [p.name for p in pdfs]
        default_idx = 0
        selection = st.selectbox("Select requirement PDF", pdf_names, index=default_idx)
        selected_pdf = pdfs[pdf_names.index(selection)]
        info = get_pdf_info(selected_pdf)
        col1, col2 = st.columns([3, 1])
        with col1:
            st.markdown(f"**Selected:** {info['name']}")
            st.write(f"Path: `{info['path']}`")
            st.write(f"Size: {info['size_kb']} KB")
            st.write(f"Modified: {info['modified']}")
        with col2:
            st.download_button("Download PDF", data=selected_pdf.read_bytes(), file_name=info["name"])

        # Generate button
        generate = st.button("Generate HLD", type="primary")

        # placeholders for progress and outputs
        progress_box = st.empty()
        log_box = st.empty()
        outputs_box = st.container()

        if generate:
            progress_box.info("Starting workflow... (this may take a while)")
            # Run streaming workflow; update UI per event
            events = run_workflow_and_stream(str(selected_pdf), workflow_type, config)

            # Render events log
            for e in events:
                etype = e.get("type")
                if etype == "node_start":
                    log_box.info(f"Started: {e.get('node')}")
                elif etype == "node_complete":
                    log_box.success(f"Completed: {e.get('node')} ({e.get('status')}) in {e.get('duration')}s")
                elif etype == "error":
                    log_box.error(f"Error: {e.get('message')}")
                elif etype == "started":
                    log_box.info("Workflow started.")
                elif etype == "completed":
                    log_box.success("Workflow completed.")
                else:
                    log_box.write(f"{e}")

            # After complete, try to read output paths from the last state (best-effort)
            # We expect the last event to include final state if using NodeManager stream.
            final_state = None
            for e in reversed(events):
                if isinstance(e.get("state"), dict):
                    final_state = e.get("state")
                    break

            # If no final_state found, attempt to load from output/ folder by requirement name
            output_candidates = []
            if final_state:
                out = final_state.get("output") or {}
                # if output is dict-like, find hld paths
                if isinstance(out, dict):
                    hld_md = out.get("hld_md_path") or out.get("hld")
                    hld_html = out.get("hld_html_path") or out.get("hld_html")
                    diagrams_html = out.get("diagrams_html_path") or out.get("diagrams_html")
                    output_candidates = [hld_md, hld_html, diagrams_html]
            # Show outputs if available
            with outputs_box:
                st.markdown("## Results")
                if final_state:
                    # Show extracted markdown
                    extracted = None
                    try:
                        extracted = final_state.get("extracted", {})
                        if hasattr(extracted, "get"):
                            md = extracted.get("markdown") or extracted.get("markdown_text")
                        else:
                            md = None
                    except Exception:
                        md = None

                    render_markdown_section("Extracted Requirements (PRD)", md or "")

                    # Authentication
                    auth = final_state.get("authentication") or {}
                    render_json_pretty("Authentication & Security", auth)

                    # Integrations
                    integrations = final_state.get("integrations") or []
                    render_json_pretty("Integrations", integrations)

                    # Domain
                    domain = final_state.get("domain") or {}
                    render_json_pretty("Domain (entities & apis)", domain)

                    # Behavior
                    behavior = final_state.get("behavior") or {}
                    render_json_pretty("Behavior (use_cases, nfrs, risks)", behavior)

                    # Diagrams area: show links if available
                    out_obj = final_state.get("output") or {}
                    hld_md_path = None
                    hld_html_path = None
                    diagrams_html_path = None
                    if isinstance(out_obj, dict):
                        hld_md_path = out_obj.get("hld_md_path") or out_obj.get("hld_md")
                        hld_html_path = out_obj.get("hld_html_path") or out_obj.get("hld_html")
                        diagrams_html_path = out_obj.get("diagrams_html_path") or out_obj.get("diagrams_html")
                    # Normalize paths (resolve relative → absolute) and provide links
                    if hld_md_path:
                        try:
                            hld_md_path = str(Path(hld_md_path).resolve())
                        except Exception:
                            pass
                    if hld_html_path:
                        try:
                            hld_html_path = str(Path(hld_html_path).resolve())
                        except Exception:
                            pass
                    if diagrams_html_path:
                        try:
                            diagrams_html_path = str(Path(diagrams_html_path).resolve())
                        except Exception:
                            pass

                    if hld_md_path and Path(hld_md_path).exists():
                        st.markdown("### HLD Markdown")
                        st.download_button("Download HLD.md", data=Path(hld_md_path).read_bytes(), file_name="HLD.md")
                    if hld_html_path and Path(hld_html_path).exists():
                        st.markdown("### HLD HTML")
                        st.markdown(f"[Open HLD.html]({Path(hld_html_path).as_uri()})")
                    if diagrams_html_path and Path(diagrams_html_path).exists():
                        st.markdown("### Diagrams")
                        st.markdown(f"[Open Diagrams Viewer]({Path(diagrams_html_path).as_uri()})")
                else:
                    st.info("No final state captured. Check output/ folder for generated artifacts.")

    # -------------------------
    # Tab 2: ML Training (stub / integration)
    # -------------------------
    with tabs[1]:
        st.header("ML Training (Dataset & Models)")
        st.info("ML training UI is a lightweight control panel. Training can be long — run locally.")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("Generate synthetic dataset (30k rows)"):
                st.success("Dataset generation triggered. Check ml/training for CSV output.")
        with col2:
            if st.button("Train models"):
                st.warning("Training started (this could take a long time). Running in-process from Streamlit is not recommended.")

        st.markdown("Model training results and metrics will appear here when implemented.")

    # -------------------------
    # Tab 3: Quality Prediction (stub)
    # -------------------------
    with tabs[2]:
        st.header("Quality Prediction")
        st.info("Use this tab to load trained models and predict HLD quality scores.")
        st.markdown("Quick scenarios:")
        st.write("- Excellent HLD")
        st.write("- Good HLD")
        st.write("- Poor HLD")
        st.markdown("Custom feature sliders and model predictions will be integrated here.")

    # Footer
    st.sidebar.markdown("---")
    st.sidebar.caption("DesignMind GenAI — HLD Generator (local)")

if __name__ == "__main__":
    main()
