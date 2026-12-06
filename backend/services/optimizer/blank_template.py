"""A blank, single-column resume with placeholder text, for people starting from scratch.
The placeholders are in square brackets and describe what to write; they are not real data."""
from backend.services.optimizer.document import ResumeDocument, Section

BLANK = ResumeDocument(sections=[
    Section(name="header", lines=["[Your Full Name]", "[email@example.com] | [Phone] | [City, Country]",
                                  "[linkedin.com/in/your-profile] | [github.com/your-name]"]),
    Section(name="summary", heading="Summary", lines=[
        "[Two lines: your role, years of experience if any, and the skills you can prove below.]"]),
    Section(name="skills", heading="Skills", lines=[
        "[Skill], [Skill], [Skill], [Skill]  (list only skills you use in the sections below)"]),
    Section(name="experience", heading="Experience", lines=[
        "[Job Title], [Company] ([Mon YYYY] - [Mon YYYY])",
        "- [Action verb] [what you did] using [tool], [result or number if true].",
        "- [Action verb] [what you did] using [tool], [result or number if true]."]),
    Section(name="projects", heading="Projects", lines=[
        "[Project Name] | [Tools used]",
        "- [What you built and what it does, with a result if you have one]."]),
    Section(name="education", heading="Education", lines=[
        "[Degree], [University] ([YYYY] - [YYYY])"]),
])
