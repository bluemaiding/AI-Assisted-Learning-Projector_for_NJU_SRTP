"""Command-line entry points; all live commands share Session/Connection with Tk."""
import argparse
import json
from pathlib import Path
import sys
import time
from serial.tools import list_ports
from .session import Session
from .transport import Connection, real_serial
from .demo import DemoSerial
from .workflow import evaluate

ROOT=Path(__file__).resolve().parents[2]

def ports():
    return [(p.device,p.description) for p in list_ports.comports()]

def positive_seconds(value):
    value=float(value)
    if not 0 < value <= 86400: raise argparse.ArgumentTypeError('时长必须大于 0 且不超过 86400 秒')
    return value

def parser():
    p=argparse.ArgumentParser(description='ESP32-S3 无外设测试；不会自动烧录。默认打开图形窗口。')
    sub=p.add_subparsers(dest='action')
    sub.add_parser('ports',help='仅列出串口，不连接')
    for name in ('gui','info','selftest','run','suite'):
        s=sub.add_parser(name)
        s.add_argument('--port',help='板子 COM 接口对应的 Windows 端口，如 COM5')
        s.add_argument('--output',type=Path,default=ROOT/'runs')
        s.add_argument('--offline-demo',action='store_true',help='显式离线软件测试：不能作为上板证据')
        if name=='selftest':s.add_argument('--repeat',type=int,choices=range(1,101),default=3)
        if name=='run':
            s.add_argument('--rate',type=int,choices=(10,50,100),default=100)
            s.add_argument('--mode',choices=('tap','drag'),default='drag')
            s.add_argument('--seconds',type=positive_seconds,default=60)
    return p

def print_json(data):
    print(json.dumps(data,ensure_ascii=False,indent=2))

def preflight(connection, session, repeat=1):
    # Opening queues STOP then INFO. An explicit INFO also waits behind the handshake.
    info=connection.request('INFO').data
    print('设备信息：');print_json(info)
    if session.source=='hardware' and info.get('capacity_match') is not True:
        raise RuntimeError('容量不匹配/未知：停止在第一关，暂不开始事件运行')
    for i in range(repeat):
        result=connection.request('SELFTEST').data
        print(f'PSRAM 自检 {i+1}/{repeat}：');print_json(result)
        if session.source=='hardware' and result.get('ok') is not True:
            raise RuntimeError('PSRAM 自检失败：停止在第一关')
        if i+1<repeat:time.sleep(.2)


def capture_run(connection,session,rate,mode,seconds):
    response=connection.request('START',rate,mode)
    print(f"模拟 {mode} / {rate} Hz / {seconds:g} 秒 / run={response.data['run']}")
    deadline=time.monotonic()+seconds;next_ping=time.monotonic()+5
    try:
        while time.monotonic()<deadline:
            if not connection.connected:raise RuntimeError(connection.error or '串口已断开')
            with session.lock:
                if session.active is None:raise RuntimeError('运行已中断/设备复位，需重新自检')
            if time.monotonic()>=next_ping:
                connection.request('PING');next_ping=time.monotonic()+5
            time.sleep(min(.03,max(0,deadline-time.monotonic())))
    finally:
        # STOP ACK is ordered after all accepted UART events, enabling tail reconciliation.
        if connection.connected:connection.request('STOP')
    session.export()
    print_json(session.snapshot()['runs'][-1])


def main(argv=None):
    p=parser();args=p.parse_args(argv)
    if args.action is None:args=p.parse_args(['gui'])
    if args.action=='ports':
        found=ports()
        for port,description in found:print(f'{port}\t{description}')
        if not found:print('当前没有检测到串口；检查 COM 接口和 USB 数据线。')
        return 0
    if args.action=='gui':
        from .gui import launch
        launch(args.output,args.offline_demo,args.port)
        return 0
    if not args.port and not args.offline_demo:p.error('需指定 --port COMx；不会自动猜测设备端口')
    offline=args.offline_demo
    if offline:print('【离线软件测试】没有访问开发板，PSRAM/容量/物理串口均未测试。')
    session=Session(args.output,source='offline_test' if offline else 'hardware')
    session.metadata['execution_complete']=False
    session.metadata['command']=vars(args).copy()
    session.metadata['command']['output']=str(args.output)
    connection=Connection(session,DemoSerial if offline else real_serial)
    code=0
    try:
        connection.open(args.port or 'OFFLINE')
        if args.action=='info':
            print_json(connection.request('INFO').data);session.metadata['execution_complete']=True
        else:
            preflight(connection,session,args.repeat if args.action=='selftest' else 1)
            if args.action=='run':capture_run(connection,session,args.rate,args.mode,args.seconds)
            elif args.action=='suite':
                session.metadata['profile']='10/50/100 Hz 各60秒 + 100Hz 600秒；全部模拟drag'
                for rate,seconds in ((10,60),(50,60),(100,60),(100,600)):
                    capture_run(connection,session,rate,'drag',seconds)
            session.metadata['execution_complete']=True
            if args.action in ('run','suite'):
                assessment=evaluate(session.snapshot());print_json(assessment)
                if not assessment['checks_pass']:code=1
    except KeyboardInterrupt:
        session.note('用户中断，计划时长未完成');code=130
    except Exception as exc:
        session.note('任务失败：'+str(exc));print('失败：'+str(exc),file=sys.stderr);code=1
    finally:
        connection.close();session.close()
        print('结果目录：'+str(session.directory))
    return code
