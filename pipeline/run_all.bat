@echo off
REM Runs steps 1-4. Working directory: pipeline/. Requires the "corona" conda env.
python scripts\01_inventory.py || exit /b 1
python scripts\02_rectify.py   || exit /b 1
python scripts\03_mosaic.py    || exit /b 1
python scripts\03b_clip_aoi.py || exit /b 1
python scripts\04_tiles.py     || exit /b 1
echo Done. Outputs are in ..\web_out
