@echo off
REM Run from the pipeline folder inside the "corona" conda env:  conda activate corona
python scripts\01_inventory.py || exit /b 1
python scripts\02_rectify.py   || exit /b 1
python scripts\03_mosaic.py    || exit /b 1
python scripts\03b_clip_aoi.py || exit /b 1
python scripts\04_tiles.py     || exit /b 1
echo Done. Outputs are in ..\web_out
