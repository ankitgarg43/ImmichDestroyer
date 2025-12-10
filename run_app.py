import streamlit.web.cli as stcli
import os, sys

def resolve_path(path):
    """
    Resolves paths so the app works both as a script and as a frozen EXE.
    """
    if getattr(sys, '_MEIPASS', False):
        return os.path.join(sys._MEIPASS, path)
    return os.path.join(os.path.abspath("."), path)

if __name__ == "__main__":
    # 1. Point to your main script
    script_path = resolve_path("destroyer_prod.py")
    
    # 2. Set up the environment to hide the development menu
    os.environ["STREAMLIT_GLOBAL_DEVELOPMENT_MODE"] = "false"
    os.environ["STREAMLIT_THEME_BASE"] = "dark"
    
    # 3. Mock the command line arguments
    sys.argv = [
        "streamlit",
        "run",
        script_path,
        "--global.developmentMode=false",
        "--server.headless=true",
    ]
    
    # 4. Start the engine
    sys.exit(stcli.main())