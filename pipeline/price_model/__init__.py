"""試驗：用三元樹算出的理論價當教材，訓練一個直接預測理論價的模型。說明見 README.md。"""

import os

# 這裡的矩陣都很小，多個執行緒互相等待反而更慢；要在載入 numpy 之前設定
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
