"""Product rules shared by auth, scheduler and the voice engine."""

TRIAL_DAYS = 5
CALL_MAX_SECONDS = 300      # hard cap per call
CALL_WRAPUP_SECONDS = 270   # start closing line here
CALL_WINDOW_START = "07:00"  # never dial outside this local window
CALL_WINDOW_END = "21:00"
TEST_CALLS_PER_DAY = 2
PHONE_SAMPLE_RATE = 16000
PHONE_LEAD_SECONDS = 0.25
CALL_TARGET_SECONDS = 255  # narration budget inside the 300 s cap
