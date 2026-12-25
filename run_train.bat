@echo off
chcp 65001 >nul
setlocal
rem TrashNet 6-class Anti-Overfit 2-Stage YOLO11s Training & Auto-Deploy
cd /d "%~dp0"

set "PY=server\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [ERROR] Python venv not found at %PY%
  pause
  exit /b 1
)

set "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True"
set "MPLBACKEND=Agg"

echo ============================================================
echo   TrashNet 6-Class Training Pipeline (OV2640 Anti-Overfit)
echo ============================================================
echo.

echo [1/4] Preparing dataset (data\dataset: labeled + base) ...
"%PY%" -u ml\degrade_detect.py || goto :err

echo.
echo [2/4] Running 2-stage YOLO11s fine-tuning on GPU (RTX 3050 safe) ...
"%PY%" -u ml\train_detect.py --ov2640 --model server\models\trashnet-det.pt --epochs1 15 --epochs2 12 --batch 4 --workers 0 --device 0 || goto :err

echo.
echo [3/4] Evaluating best.pt on val_real (ESP32-CAM) and base\val ...
"%PY%" -u ml\eval_detect7.py --weights ml\runs\ov2640_stage2\weights\best.pt --data data\dataset --split val_real --out data\review\eval_real --device 0 || goto :eval_err
"%PY%" -u ml\eval_detect7.py --weights ml\runs\ov2640_stage2\weights\best.pt --data data\dataset\base --split val --out data\review\eval_base --device 0 || goto :eval_err

echo.
echo [4/4] Backing up old model and deploying new best.pt to server ...
if not exist "server\models\backups" mkdir "server\models\backups"
if exist "server\models\trashnet-det.pt" (
  copy /y "server\models\trashnet-det.pt" "server\models\trashnet-det.bak.pt" >nul
  copy /y "server\models\trashnet-det.pt" "server\models\backups\trashnet-det_%DATE:~-4%%DATE:~3,2%%DATE:~0,2%_%TIME:~0,2%%TIME:~3,2%.pt" >nul 2>&1
)
copy /y "ml\runs\ov2640_stage2\weights\best.pt" "server\models\trashnet-det.pt" >nul || goto :err

echo.
echo ============================================================
echo   DONE! New model deployed to server\models\trashnet-det.pt
echo   Final plots and metrics: yolo_detect_new\results
echo   Reports: data\review\eval_real\eval_detect7.md
echo            data\review\eval_base\eval_detect7.md
echo   Restart run_server.bat to load the updated model.
echo ============================================================
pause
exit /b 0

:eval_err
echo.
echo [FAILED] Evaluation stopped due to OOM or error. Model was NOT deployed.
pause
exit /b 1

:err
echo.
echo [FAILED] Training stopped due to an error. Check output above.
pause
exit /b 1
