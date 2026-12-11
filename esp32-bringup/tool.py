"""ESP32-S3 bring-up launcher. Uses the Python interpreter running this file."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent/'host'))
from bringup.cli import main
if __name__=='__main__':raise SystemExit(main())
