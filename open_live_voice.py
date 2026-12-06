"""Open finite Voice controls on demand; no capture on launch."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from ultron_voice.live_gui import main
if __name__=="__main__":main()
