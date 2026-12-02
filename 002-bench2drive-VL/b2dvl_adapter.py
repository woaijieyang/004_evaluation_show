'''Bench2Drive-VL框架的公开问答适配；不加载模型，不改控制或原始返回值。'''
from b2d_show.sdk import publish_vl,publish_status


def before_question(worker,args,kwargs):
    '''在真实HTTP调用之前发布阶段，不修改Bubble或参数。'''
    qid=args[1] if len(args)>1 else kwargs.get('qid')
    frame=args[2] if len(args)>2 else kwargs.get('frame')
    publish_status('vlm_question',detail='VLM正在处理 Q'+str(qid),question_id=qid,
                   source_frame=frame,clock_domain='benchmark_frame')


def after_question(worker,output):
    '''输出保持原对象，只更新阶段；该函数不发布第二份回答。'''
    publish_status('vlm_question',status='ready',detail='VLM回答已收到')
    return None


def capture_chain(worker, output):
    '''读取官方ask_single_frame的(json_content,json_file_name)返回值。

    QA是list[dict]；qid是题目类型，同一帧同一qid可以对应多个对象，不能用qid作唯一事件ID。
    frame_number属于benchmark_frame，不是CARLA frame；实际控制帧由记录器另外关联。
    '''
    if not isinstance(output, tuple) or len(output) != 2:
        raise ValueError('官方问答返回结构与已声明协议不符')
    content, _ = output
    chain = worker.chain
    references = set(chain.get('USE_GT', []))
    answers = content.get('QA', {}).get('Category', [])
    # transport的Cameras清单可能包含全部相机；实际模型只按官方配置选其中图像。
    # ANNO/CONCAT是框架派生输入，不冒充Agent原始传感器或观察器GT BEV。
    keys=['ANNO_BEV'] if worker.use_bev else ['CAM_FRONT_CONCAT','CAM_BACK_CONCAT'] if worker.all_camera else ['ANNO_CAM_FRONT']
    input_refs=[{'sensor_id':key,'role':'framework_selected_model_input',
                 'selection_basis':'official USE_BEV / USE_ALL_CAMERAS configuration'}
                for key in keys if key in content.get('Cameras',{})]
    nodes = [{'id': str(qid), 'label': 'Q' + str(qid),
              'reference': qid in references}
             for qid in chain.get('ORDER', chain.get('NODE', []))]
    edges = [{'from': str(a), 'to': str(b)}
             for a, targets in chain.get('EDGE', {}).items() for b in targets]
    def latency(item):
        start,end=item.get('Q_timestamp'),item.get('A_timestamp')
        return max(0.,(end-start)*1000) if isinstance(start,(int,float)) and isinstance(end,(int,float)) else None
    summaries = [
        {'question_id': item.get('qid'), 'question':item.get('actual_Q',item.get('Q')), 'answer': item.get('VLM_answer'),
         'gt_reference': item.get('qid') in references,
         'latency_ms':latency(item),'latency_scope':'question_to_answer'}
        for item in answers
    ]
    for index,item in enumerate(answers):
        qid = item.get('qid')
        # GT替代节点明确标注reference；不能作为模型回答正确或模型独立推理的证据。
        question_time, answer_time = item.get('Q_timestamp'), item.get('A_timestamp')
        latency = max(0., (answer_time-question_time)*1000) if isinstance(question_time,(int,float)) and isinstance(answer_time,(int,float)) else None
        publish_vl(
            source='Bench2Drive-VL官方InferenceWorker.ask_single_frame',
            question_id=qid,
            question=item.get('actual_Q', item.get('Q')),
            answer=item.get('VLM_answer'),
            gt_reference=qid in references,
            status='reference_substituted' if qid in references else 'model_answered',
            source_frame=content.get('frame_number'),
            clock_domain='benchmark_frame',
            frame_alignment='benchmark帧号原样保留；观测控制帧由记录器独立关联',
            latency_ms=latency,
            latency_scope='question_to_answer',
            input_refs=input_refs,
            pipeline={'nodes': nodes, 'edges': edges, 'active_node': str(qid)},
            # 每题事件只存本题；最后一题携带整帧节点摘要供动作回放，避免重复九遍。
            reasoning_nodes=summaries if index==len(answers)-1 else None,
        )
    publish_status('recording',status='waiting',detail='问答链已完成，继续仿真')
    return None


HOOKS = [{
    'module': 'inference_workers',
    'class': 'InferenceWorker',
    'method': 'ask_single_frame',
    'extract': capture_chain,
},{'module':'inference_workers','class':'InferenceWorker','method':'interact_with_model',
   'before':before_question,'extract':after_question}]
