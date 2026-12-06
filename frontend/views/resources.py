import requests
import streamlit as st

from frontend.services import api_client


def render():
    """Render the resources page"""
    
    st.title("📚 Resources & Tips")
    st.markdown("Learn how to optimize your resume for ATS systems")
    
    # ATS Tips
    st.markdown("## 🎯 ATS Optimization Tips")
    
    col1, col2 = st.columns(2)
    
    with col1:
        st.markdown("""
        ### ✅ Do's
        - Use standard section headings
        - Include relevant keywords from job description
        - Use simple, clean formatting
        - List skills explicitly
        - Quantify achievements with numbers
        - Use standard fonts (Arial, Calibri, Times New Roman)
        - Save as PDF or DOCX
        """)
    
    with col2:
        st.markdown("""
        ### ❌ Don'ts
        - Avoid tables and text boxes
        - Don't use headers/footers for important info
        - Avoid images and graphics
        - Don't use unusual fonts
        - Avoid columns (use single column layout)
        - Don't keyword stuff
        - Avoid abbreviations without spelling out first
        """)
    
    st.markdown("---")
    
    # Common ATS Keywords
    st.markdown("## 🔑 Common ATS Keywords by Industry")
    
    tab1, tab2, tab3 = st.tabs(["💻 Tech", "💼 Business", "🎨 Creative"])
    
    with tab1:
        st.markdown("""
        **Software Development:**
        - Programming languages (Python, Java, JavaScript)
        - Frameworks (React, Django, Spring)
        - Tools (Git, Docker, Kubernetes)
        - Methodologies (Agile, Scrum, CI/CD)
        """)
    
    with tab2:
        st.markdown("""
        **Business & Management:**
        - Project management
        - Stakeholder engagement
        - Budget management
        - Strategic planning
        - Team leadership
        """)
    
    with tab3:
        st.markdown("""
        **Creative & Design:**
        - Adobe Creative Suite
        - UI/UX Design
        - Wireframing & Prototyping
        - Brand identity
        - Visual communication
        """)
    
    st.markdown("---")
    
    # Resume Templates
    st.markdown("## 📄 ATS-Friendly Resume Templates")
    st.markdown("Single-column, text-based layouts with standard headings, which ATS software reads "
                "reliably. Replace every [bracketed] placeholder, and delete lines that do not apply.")
    token = st.session_state.get("access_token")
    if not token:
        st.info("Sign in to download the templates.")
    else:
        cols = st.columns(2)
        for column, template in zip(cols, ("classic", "compact")):
            with column:
                fmt = st.selectbox("Format", ["pdf", "docx"], format_func=str.upper, key=f"tpl_fmt_{template}")
                if st.button(f"Prepare {template.capitalize()} template", key=f"tpl_btn_{template}"):
                    try:
                        response = api_client.optimizer("GET", "blank-template", token,
                                                        params={"format": fmt, "template": template})
                        st.session_state[f"tpl_file_{template}"] = (fmt, response.content)
                    except requests.RequestException as exc:
                        st.error(f"Could not prepare the template: {exc}")
                ready = st.session_state.get(f"tpl_file_{template}")
                if ready:
                    st.download_button(f"Download {template.capitalize()} ({ready[0].upper()})", ready[1],
                                       file_name=f"resume_template_{template}.{ready[0]}",
                                       key=f"tpl_dl_{template}")
