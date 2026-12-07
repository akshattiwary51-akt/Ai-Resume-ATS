# Custom resume sections

A custom section has a stable `id`, `title`, `type` (`text`, `bullets` or `records`), its content, and `visible`. Order is kept in `section_order` together with the built-in sections; built-ins can be hidden through `hidden_sections`.

- Presets: Awards, Publications, Research, Leadership, Volunteering, Open Source Contributions, Coursework, Languages, Interests, Professional Memberships, Patents, Achievements, Extracurricular Activities, References, or a blank custom one.
- Add, edit, reorder, hide, duplicate (fresh ids) and delete from "Sections" on the Edit view.
- A title may not repeat a built-in section name (error) or another custom title (warning).
- They are kept in drafts, versions, editing, PDF and DOCX under their own heading.
- They are not read as skills: the ATS score text leaves them out, so an organisation or award name cannot be credited as a skill. A consequence is that content only placed in a custom section does not raise the score.
- Uploaded resumes with unknown headings are imported into custom sections without dropping lines.
