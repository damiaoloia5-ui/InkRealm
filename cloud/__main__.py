"""Local operator entry point. Network exposure is explicit, never automatic."""
import argparse
import getpass
from cloud.settings import Settings
from cloud.store import CloudStore
from cloud.identity import Identity


def main():
    parser=argparse.ArgumentParser(description='墨境云服务管理')
    parser.add_argument('command',choices=['serve','bootstrap-admin','backup','send-mail','maintenance'])
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=14800)
    args=parser.parse_args()
    settings=Settings.from_environment()
    if args.command=='serve':
        import uvicorn
        from cloud.app import create_app
        uvicorn.run(create_app(settings),host=args.host,port=args.port,access_log=False,
                    proxy_headers=True,forwarded_allow_ips='127.0.0.1')
    elif args.command=='maintenance':
        import time
        from cloud.privacy import maintenance
        print(maintenance(CloudStore(settings), time.time()))
    elif args.command=='backup':
        print(CloudStore(settings).backup().name)
    elif args.command=='send-mail':
        from cloud.mail import MailSettings, send_pending
        print(send_pending(CloudStore(settings),MailSettings.from_environment()))
    else:
        email=input('管理员邮箱：').strip()
        password=getpass.getpass('管理员密码（至少 12 字符）：')
        if password!=getpass.getpass('再次输入密码：'):raise ValueError('两次密码不一致。')
        uri=Identity(CloudStore(settings)).bootstrap_admin(email,password,['administrator'])
        print('以下绑定地址仅用于你自己的验证器，请勿转发或记录在日志中：')
        print(uri)


if __name__=='__main__':main()
