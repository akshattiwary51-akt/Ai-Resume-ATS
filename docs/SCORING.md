# How scoring works (version 2.0)

Two separate scores, each a weighted mean of the components that could be assessed.
These are heuristics chosen for this tool. They are not calibrated against any employer's
system and do not predict acceptance or interviews.

## General ATS compatibility

| Component | Weight | Rule |
|---|---|---|
| Formatting & structure | 20% | Experience 25, Education 20, Skills 20, Summary 10, Projects 10, at least 3 bullets 15 |
| ATS parseability | 20% | 100, minus the shortfall below 150 words, 15 for >10 table characters, 25 for unreadable characters |
| Skill evidence | 20% | Share of listed skills supported by experience, projects or certifications |
| Content quality | 15% | Action-verb openings 60, no weak openers or first person 20, 6–35 words 20 |
| Achievement quality | 15% | Share of statements with a measurable result; full marks at 50% |
| Contact & profile | 10% | Email 40, phone 30, LinkedIn 15, GitHub/portfolio 15 |

## Job match (only with a job description)

| Component | Weight | Rule |
|---|---|---|
| Skill relevance | 55% | Recognised JD skills found in the resume; preferred skills count half |
| Experience relevance | 25% | Dated experience ÷ years asked; unavailable if either is missing |
| Keyword relevance | 20% | Up to 15 other frequent JD terms found in the resume |

An unavailable component earns nothing and its weight is shared among the others;
`weight_coverage` reports how much was assessed. With no recognised JD skills, no match
score is given.

## Bands

85+ strong · 70–84.9 good · 50–69.9 needs work · below 50 major gaps

## Changing weights

Set `ATS_GENERAL_WEIGHTS` or `ATS_JOB_MATCH_WEIGHTS` to a JSON object. Unknown names,
negative or non-numeric values and all-zero weights are rejected at startup.

## Known limits

- Only skills in `backend/data/skill_taxonomy.json` are recognised.
- Grammar is not checked.
- Section, bullet and date detection can miss unusual or multi-column layouts.
- Years of experience come only from date ranges in the Experience section.
- "Present" is measured to today, so experience relevance can change over time.
- Scores from version 2.0 are not comparable with previously saved ones.
