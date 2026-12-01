'''GT展示接口；相机、投影和图像处理实现统一位于simulator模块。'''
from .simulator import (
    is_bev, rotation, project, convex_hull, ego_overlay, bev_image,
    asset_overlay, bev_png,
)
