# Resume Builder

Screen: **Resume Builder**. Fill in contact details, summary, skills, experience, projects,
education and certifications, then **Save resume**.

- The result is saved as a normal version (no parent), so it can be scored, optimized,
  compared, exported (PDF or DOCX, classic or compact) and deleted like an uploaded resume.
- Only what you type is used. Nothing is generated, and sections you leave empty are omitted.
- Skills are de-duplicated ignoring capitalisation. Blank bullets are dropped.
- Endpoint: `POST /api/v1/optimizer/build` (authenticated, rate limited as "heavy").
  Validation errors return 422 with a message.

## Limits
- Up to 6 jobs, 6 projects, 4 schools; bullets are one line each (600 characters).
- Entries are kept in the browser session until saved; there is no draft saving, and
  editing a saved version is done through the optimizer, not the form.
- Dates are free text and are not validated.
- Only the standard sections are supported (no languages, awards or publications).
- The score reflects what you typed. A very short resume scores low on parseability.
