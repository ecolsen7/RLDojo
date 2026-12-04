import os
import sys

# Dojo modules import each other as flat top-level modules (e.g. `import utils`),
# exactly as RLBot runs them from inside the Dojo/ directory.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Dojo"))
