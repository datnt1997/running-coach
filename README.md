# Running Coach Agent

## Input from stakeholders
- This agent will help user with their running training, provide them with a plan and help them stick to it. 
- It reads the user's runs from their watch's FIT files: uploaded, or pulled from Garmin for the owner of a Garmin Connect Personal API key.

## Input from users
- User's goal (run a 5k, a 10k, a marathon, etc.)
- User's current fitness (VDOT, from a recent race result)
- User's running history
- User's availability (how many days a week they can run)
- User's preferences (preferred running times, preferred running locations, etc.)

## Output from users
- User's running data (from FIT files)

## Running tests

From the repo root, with Docker running and the dev dependencies installed (`pip install -e ".[dev]"`, in `.venv` or an active virtual environment):

```bash
scripts/test.sh                              # all tests
scripts/test.sh tests/test_goal_endpoint.py  # one file (arguments are passed to pytest)
```

The script starts the disposable test database (in memory, port 5434) and points `TEST_DATABASE_URL` at it, unless you have already exported that variable in your shell. It never uses `DATABASE_URL`.
