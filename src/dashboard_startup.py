"""Keep old Streamlit sessions from combining cached modules with an updated app."""

import os
from pathlib import Path
import sys


def check_dashboard_source(st, checkout: Path) -> None:
    """Run before importing the dashboard or opening the research profile."""
    expected = os.getenv("STOCK_RESEARCH_LAUNCH_FINGERPRINT")
    if expected:
        from scripts.launch_personal_dashboard import _source_fingerprint

        try:
            if expected == _source_fingerprint(checkout):
                return
        except OSError:
            pass
    else:
        # Older, manually started servers predate the launcher fingerprint.
        recency = sys.modules.get("src.observation_recency")
        if recency is None or hasattr(recency, "load_monitor_price_evidence"):
            return

    st.set_page_config(page_title="Reopen Stock Analysis")
    st.title("Reopen Stock Analysis")
    st.write("This session could not verify that it is running the current app files.")
    st.markdown(
        "On your Mac, double-click **Open-Stock-Analysis.command** and use the new tab it opens. "
        "Keep its Terminal window open while you work."
    )
    st.caption("Refreshing this old tab will keep using the same server.")
    st.stop()
