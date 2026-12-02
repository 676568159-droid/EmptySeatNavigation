# 成员 2 检测与跟踪评测报告

## 基线与验收状态

| 项目 | 基线配置 | 食堂评测结果 |
| --- | --- | --- |
| 人体检测 | YOLOv8n，`person` 类别 0，输入尺寸 640 | mAP50、mAP50–95 待测 |
| 多目标跟踪 | IoU 关联阈值 0.25，最多保留 10 帧未匹配轨迹，较新的轨迹优先关联。短时遮挡后结合运动预测恢复 ID | MOTA、漏检、误检、ID 切换次数待测 |
| 视频 Demo | 检测置信度阈值 0.35，人体框坐标使用原图像素 | 待用真实食堂视频检查坐姿、远处小目标、遮挡和交叉 |

正式成绩待成员 4 提供标注。检测需要独立的评测图像和人体框。跟踪需要原视频和逐帧人体框，同一人在同一视频中使用相同标注 ID。开发自测已跑通人体 mAP、MOTA 和标注视频导出，并验证了短时漏检后的 ID 恢复。这些结果只验证程序可用。

## 评测方法

1. 按视频或拍摄时段划分开发集和测试集。记录数据版本、视频时段、分辨率、帧率、模型及参数。
2. 检测用 Ultralytics 验证流程计算人体 mAP50 和 mAP50–95。图像标注使用 YOLO 格式，人体类别为 `0`。AP 使用低置信度截断 `0.001` 并按置信度排序，视频 Demo 使用固定阈值 `0.35`。
3. 跟踪使用 TrackEval 的 CLEAR 关联，真值与预测框的匹配阈值为 IoU `0.5`。MOTA 按 `1 - (漏检 + 误检 + ID 切换) / 真值框数` 计算。多段视频分别运行，再按累计错误数和累计真值框数汇总。
4. 每个异常记录视频、帧号、现象和截图位置。重点检查遮挡恢复后、两人交叉时和画面远端。改参数后用相同的数据与命令复测。

[Ultralytics 验证文档](https://docs.ultralytics.com/modes/val) · [TrackEval](https://github.com/JonathonLuiten/TrackEval)

## 运行命令

从项目根目录运行。`python` 指已安装视觉依赖的 Python，额外的 MOTA 依赖统一列在 `vision/requirements-eval.txt`。

```powershell
python -m pip install -r vision/requirements-eval.txt
python -m vision.demo_tracking --video "食堂视频.mp4" --model "yolov8n.pt" --device cpu
python -m vision.evaluate detect --data "dataset.yaml" --model "yolov8n.pt"
python -m vision.evaluate track --video "食堂视频.mp4" --annotations "tracks.csv" --model "yolov8n.pt"
```

检测命令默认用 YAML 的 `val` 划分，若 YAML 已配置留出的 `test` 划分，可显式传 `--split test`。跟踪 CSV 首行固定为 `frame,id,x,y,w,h`。帧号从 `1` 开始，`x,y` 是左上角，`w,h` 是宽高，单位为原图像素。视频须逐帧标注，空帧可省略。没有 CSV 行的帧按无人计算。

Demo 默认写入 Git 已忽略的 `data/tracking-demo.mp4`。需要保留多次结果时，可以用 `--out` 指定仓库外的路径。

```csv
frame,id,x,y,w,h
1,7,124,80,41,98
2,7,128,80,41,98
```

## 提交前自测结果

| 样本 | 结果 |
| --- | --- |
| 检测开发样本（1 张图、3 个标注框） | mAP50 1.000，mAP50–95 0.911 |
| 跟踪开发样本（8 帧、24 个标注框） | MOTA 1.000，漏检 0，误检 0，ID 切换 0 |
| 108 帧合成双人交叉视频 | 带框视频导出成功。遮挡结束后两人的 ID 与交叉前一致 |

## 正式结果记录

| 数据与版本 | 指标 | 结果 |
| --- | --- | --- |
| 食堂人体框测试集 | mAP50 / mAP50–95 | 待标注 |
| 食堂连续视频测试集 | MOTA / FN / FP / IDSW | 待标注 |
