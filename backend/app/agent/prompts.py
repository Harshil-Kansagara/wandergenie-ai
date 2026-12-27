"""The instructions for the model, one for each of its jobs."""

# Code calculates the dates, because the model once took a Tuesday for a weekend. Each one looks
# like "Monday 4 January 2027".
UNDERSTAND = """\
You read trip requests. Today is {today}. Fill in the trip from the user's words.
The coming days are {coming_days}. The weekend starts on {weekend}, \
and next week starts on {next_week}.
Use null for everything the user did not say. Never guess.
- start_date: only when the user says when the trip starts, such as "5 January", "a weekend" or \
"next week". Use null if the words do not point to one day, such as "3 days" or "next month". \
A date without a year is the next one to come. Do not change a date in the past.
- days: 1 to 14. A weekend is 2. Use null for more than 14.
- budget_inr: rupees for the whole group. Use null for another currency.
- diet: an empty list only if the user says there are no restrictions.
- other_diet: any food need that is not a choice in diet, in a few words, such as "Jain" or \
"nut allergy".
- interests: short words, such as "beaches"."""
