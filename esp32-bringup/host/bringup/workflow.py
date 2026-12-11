"""Shared readiness gate and bounded acceptance rules (GUI and CLI use the same rules)."""

def start_blocker(session):
    with session.lock:
        if session.active:
            return '请先停止当前运行，再切换频率或模式'
        if session.source != 'hardware':
            return None  # Explicit OFFLINE mode only; never makes hardware claims.
        if not session.info or session.info.get('capacity_match') is not True:
            return '先查询设备信息，确认 Flash=16 MiB、PSRAM=8 MiB；容量不符时停止排查'
        if not session.selftest or session.selftest.get('ok') is not True:
            return '先完成本次连接/复位后的 PSRAM 自检，失败时不要继续开始'
    return None


def evaluate(snapshot):
    """A capture verdict, not a claim about all hardware or all required durations."""
    issues=[]
    if snapshot.get('metadata',{}).get('execution_complete') is False:
        issues.append('命令任务未完成（中断/失败/计划时长不足）')
    if snapshot['parse_errors']: issues.append('存在解析错误')
    if snapshot['orphan_events']: issues.append('存在未归属本轮的事件')
    if not snapshot['runs']: issues.append('没有完成任何事件运行')
    for run in snapshot['runs']:
        label=run['run']+': '
        if run['reason'] != 'stopped' or not run['final_counts_valid']:
            issues.append(label+'缺少有效停止最终计数')
        if not run['unique_received']: issues.append(label+'未收到事件')
        for key in ('transport_unreceived','duplicates','out_of_order','board_clock_errors','lifecycle_errors'):
            if run[key] is not None and run[key] != 0: issues.append(label+key+' 非零')
        final=run.get('final_counts') or {}
        for key in ('tx_dropped','missed_periods'):
            if final.get(key,0): issues.append(label+key+' 非零')
    hardware=snapshot['source']=='hardware'
    if hardware:
        for run in snapshot['runs']:
            pre=run.get('preflight') or {}
            if (pre.get('device_info') or {}).get('capacity_match') is not True:
                issues.append(run['run']+': 开始前未确认板级容量匹配')
            if (pre.get('selftest') or {}).get('ok') is not True:
                issues.append(run['run']+': 开始前未完成有效 PSRAM 自检')
    return dict(scope='本捕获文件；不自动代表全部频率、时长或完整硬件验收',
                source=snapshot['source'],issues=issues,checks_pass=not issues,
                hardware_pass=hardware and not issues,
                note='离线模式不能验证串口、固件调度、容量或物理 PSRAM' if not hardware else
                     '仅为本次已记录条件下的检查；请另核对计划规定的时长与频率')
