'''用户输出提取接口示例：核心不会实例化网络、加载权重或调用本文件的训练代码。'''


def extract(module, output):
    '''示例接收已符合接口的 dict；自定义网络应在此明确转换坐标与张量结构。'''
    if not isinstance(output, dict) or 'paths' not in output:
        return None
    return {'source': type(module).__name__, 'coordinates': output['coordinates'],
            'paths': output['paths']}


# 默认不拦截任何模型。使用者按真实源码填写自己的 module/class/method 和 extract。
# 例如：HOOKS=[{'module':'my_package.planner','class':'MyPlanner',
#              'method':'forward','extract':extract}]
HOOKS = []
