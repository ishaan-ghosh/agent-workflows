"""Select or roll back a local preview. Never writes the real CLI homes."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import secrets
from bundle import ROOT,build,payload,require,verify


def release(checkout,key):
    require(re.fullmatch('[0-9a-f]{64}',key),'Expected full release ID')
    return verify(checkout/'.local/releases'/key)


def selected_key(checkout):
    link=checkout/'.local/preview'
    require(link.parent.resolve()==link.parent,'Unexpected preview root')
    if not os.path.lexists(link):
        return None
    require(link.is_symlink(),'Preview path occupied')
    target=os.readlink(link)
    require(re.fullmatch('releases/[0-9a-f]{64}',target),'Unmanaged preview link')
    return Path(target).name


def current(checkout=ROOT):
    key=selected_key(checkout)
    return release(checkout,key) if key else None


def select(key,checkout=ROOT):
    new=release(checkout,key)
    parent=checkout/'.local'
    fd=os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        old=selected_key(checkout)
        if old is None:
            os.symlink('releases/'+key,'preview',dir_fd=fd)
        elif old!=key:
            # A broken previous release must not prevent switching to verified bytes.
            temp='preview-'+secrets.token_hex(12)
            os.symlink('releases/'+key,temp,dir_fd=fd)
            try:
                require(os.readlink('preview',dir_fd=fd)=='releases/'+old,'Preview changed')
                os.replace(temp,'preview',src_dir_fd=fd,dst_dir_fd=fd)
            except BaseException:
                os.unlink(temp,dir_fd=fd)
                raise
        return current(checkout)
    finally:
        os.close(fd)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release_id',nargs='?',help='Select a previous local release instead of building.')
    parser.add_argument('--profile',choices=['economy','balanced','thorough'])
    args=parser.parse_args()
    if args.release_id and args.profile: parser.error('Choose a release or a profile')
    target=args.release_id or build(payload(args.profile or 'balanced')).name
    print(select(target))
