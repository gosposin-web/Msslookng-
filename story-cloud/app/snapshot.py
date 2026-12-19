"""Encrypted, conditional cloud checkpoints for an ephemeral free server."""
import asyncio
import os
import logging
import secrets
import sqlite3
import tempfile
import time
import zlib
from contextlib import suppress
from pathlib import Path

import httpx

from .checkpoint_codec import (MAX_DATABASE, MAX_PATCH, MAX_PATCHES, MAX_WIRE,
                               apply_patch, encode_patch, unpack_frames)

LEASE_TICK_SECONDS = 5
LEASE_RENEW_MARGIN = 70


class SnapshotError(RuntimeError):
    pass


class SnapshotStore:
    def __init__(self,db,config,transport=None):
        self.db=db
        self.config=config
        self.cipher=config.cipher()
        self.owner=secrets.token_hex(24)
        self.client=httpx.AsyncClient(base_url=config.snapshot_site_url,
            headers={'OAI-Sites-Authorization':'Bearer '+config.snapshot_site_token,
                     'X-Story-Cloud-Key':config.bridge_secret,'X-Story-Instance':self.owner},
            timeout=20,follow_redirects=False,transport=transport)
        self.revision=1
        self.saved=0
        self.etag=None
        self.ready=False
        self.error=''
        self.lock=asyncio.Lock()
        self.lease_lock=asyncio.Lock()
        self._loss_notified=False
        self.deadline=0
        self.restore_generation=0
        self.supports_patches=False
        self.last_snapshot=None
        self.patch_count=0
        self.chain_bytes=0
        self.base_bytes=0
        self.db.on_change=self.changed

    def changed(self):
        self.revision+=1

    @property
    def healthy(self):
        return self.ready and self.deadline>time.time()+5 and not self.error

    async def _request(self,method,path,**kwargs):
        try:
            response=await self.client.request(method,path,**kwargs)
        except Exception:
            raise SnapshotError('Облачное сохранение временно недоступно.') from None
        return response

    async def acquire(self):
        async with self.lease_lock:
            return await self._acquire()

    async def _acquire(self):
        response=await self._request('POST','/internal/lease')
        if response.status_code==409:
            return False
        if response.status_code!=200:
            raise SnapshotError('Не удалось открыть облачное хранилище.')
        try:
            deadline=int(response.json()['expires'])
            if deadline<=time.time()+5:
                raise ValueError('Expired lease')
        except (ValueError,TypeError,KeyError,OverflowError):
            raise SnapshotError('Хранилище вернуло некорректный срок блокировки. Повторяем подключение.') from None
        self.deadline=deadline
        return True

    def _snapshot_data(self):
        # SQLite backup captures the WAL consistently, then produces a self-contained file.
        with tempfile.TemporaryDirectory(prefix='story-checkpoint-') as folder:
            path=Path(folder)/'state.sqlite3'
            target=sqlite3.connect(path)
            try:
                with self.db.connect() as source:
                    source.backup(target)
                target.execute('PRAGMA journal_mode=DELETE')
            finally:
                target.close()
            data=path.read_bytes()
        if len(data)>MAX_DATABASE:
            raise SnapshotError('База превысила размер бесплатного режима.')
        return data

    def _snapshot(self):
        return self.cipher.encrypt(zlib.compress(self._snapshot_data(),level=3))

    def _decrypt_frame(self,frame,limit):
        compressed=self.cipher.decrypt(frame)
        decoder=zlib.decompressobj()
        data=decoder.decompress(compressed,limit+1)
        if len(data)>limit or not decoder.eof or decoder.unused_data:
            raise ValueError('Invalid checkpoint size')
        return data

    async def restore(self):
        response=await self._request('GET','/internal/snapshot')
        self.supports_patches=response.headers.get('X-Story-Snapshot-Codec')=='sqlite-pages-v1'
        if response.status_code==404:
            self.etag=None
            self.last_snapshot=None
            self.patch_count=self.chain_bytes=self.base_bytes=0
            self.restore_generation+=1
            return
        if response.status_code!=200 or len(response.content)>MAX_WIRE:
            raise SnapshotError('Не удалось прочитать облачное сохранение.')
        if not response.headers.get('etag'):
            raise SnapshotError('Хранилище не передало версию сохранения. Восстановление приостановлено.')
        try:
            frames=unpack_frames(response.content)
            data=self._decrypt_frame(frames[0],MAX_DATABASE)
            for frame in frames[1:]:
                data=apply_patch(data,self._decrypt_frame(frame,MAX_PATCH))
            if not data.startswith(b'SQLite format 3\x00'):
                raise ValueError('Invalid checkpoint')
            with tempfile.TemporaryDirectory(prefix='story-restore-') as folder:
                path=Path(folder)/'state.sqlite3'
                path.write_bytes(data)
                path.chmod(0o600)
                source=sqlite3.connect(path)
                try:
                    if source.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                        raise ValueError('Checkpoint integrity failed')
                    with self.db.connect() as target:
                        source.backup(target)
                finally:
                    source.close()
            self.db.initialize_schema()
            self.etag=response.headers['etag']
            self.last_snapshot=data
            self.patch_count=len(frames)-1
            self.base_bytes=len(frames[0])
            self.chain_bytes=len(response.content)
            self.restore_generation+=1
        except Exception:
            raise SnapshotError('Сохранение не расшифровано. Проверьте постоянный ключ сервера.') from None

    def _full_payload(self,data):
        payload=self.cipher.encrypt(zlib.compress(data,level=3))
        if len(payload)>MAX_WIRE:
            raise SnapshotError('Сохранение превысило размер облачного хранилища.')
        return payload

    def _payload(self,data):
        if self.supports_patches and self.last_snapshot is not None and self.etag and self.patch_count<MAX_PATCHES:
            patch=encode_patch(self.last_snapshot,data)
            if patch is not None:
                candidate=self.cipher.encrypt(zlib.compress(patch,level=3))
                if len(candidate)<self.base_bytes*0.8 and self.chain_bytes+len(candidate)+9<min(MAX_WIRE,self.base_bytes*4):
                    return 'PATCH',candidate
        return 'PUT',self._full_payload(data)

    def _check_generation(self,generation):
        if not self.ready or self.deadline<=time.time()+5 or generation!=self.restore_generation:
            raise SnapshotError('Сервер восстанавливает облачное сохранение. Подождите.')

    async def flush(self):
        try:
            await self._flush()
        except SnapshotError as exc:
            if self.error!=str(exc):
                logging.getLogger('uvicorn.error.story_cloud').warning('storage_checkpoint_unavailable exception=SnapshotError')
            self.error=str(exc)
            raise

    async def _flush(self):
        async with self.lock:
            generation=self.restore_generation
            self._check_generation(generation)
            if self.saved==self.revision:
                self.error=''
                return
            revision=self.revision
            # Backup and encoding must not starve lease renewal or HTTP handlers.
            # The write lock still serializes all durable barriers.
            data=await asyncio.to_thread(self._snapshot_data)
            self._check_generation(generation)
            if data==self.last_snapshot:
                self.saved=revision
                self.error=''
                return
            method,payload=await asyncio.to_thread(self._payload,data)
            self._check_generation(generation)
            headers={'Content-Type':'application/octet-stream'}
            headers['If-Match' if self.etag else 'If-None-Match']=self.etag or '*'
            if method=='PATCH':
                headers['X-Story-Snapshot-Codec']='sqlite-pages-v1'
            response=await self._request(method,'/internal/snapshot',content=payload,headers=headers)
            if method=='PATCH' and response.status_code==413:
                # The rejected append did not commit; the same ETag safely guards
                # a compact full checkpoint if the server's chain bound was hit.
                method='PUT'
                payload=await asyncio.to_thread(self._full_payload,data)
                self._check_generation(generation)
                headers.pop('X-Story-Snapshot-Codec',None)
                response=await self._request(method,'/internal/snapshot',content=payload,headers=headers)
            if response.status_code in (409,412):
                self.ready=False
                raise SnapshotError('Сохранение занято другим экземпляром сервера. Задания приостановлены.')
            if response.status_code!=200:
                raise SnapshotError('Облачное сохранение не подтверждено. Новые просмотры приостановлены.')
            if not response.headers.get('etag'):
                raise SnapshotError('Хранилище не подтвердило версию сохранения. Повторяем запись.')
            self._check_generation(generation)
            self.etag=response.headers['etag']
            self.last_snapshot=data
            if method=='PATCH':
                self.patch_count+=1
                self.chain_bytes+=len(payload)+9
            else:
                self.patch_count=0
                self.base_bytes=self.chain_bytes=len(payload)
            self.supports_patches=response.headers.get('X-Story-Snapshot-Codec')=='sqlite-pages-v1'
            self.saved=revision
            self.error=''

    async def _lost(self,on_lost):
        self.ready=False
        self.deadline=0
        if not self._loss_notified:
            self._loss_notified=True
            if on_lost:
                with suppress(Exception):
                    await on_lost()

    async def _keep_lease(self,on_lost):
        while True:
            await asyncio.sleep(LEASE_TICK_SECONDS)
            if not self.ready or self.deadline>time.time()+LEASE_RENEW_MARGIN:
                continue
            try:
                if not await self.acquire():
                    self.error='Предыдущий экземпляр сервера завершает работу.'
                    await self._lost(on_lost)
            except SnapshotError as exc:
                self.error=str(exc)
                if self.deadline<=time.time()+10:
                    await self._lost(on_lost)
            except Exception as exc:
                logging.getLogger('story_cloud.storage').error('lease_renewal_failed exception=%s',type(exc).__name__)
                self.error='Облачное сохранение временно недоступно. Повторяем подключение.'
                await self._lost(on_lost)

    async def run(self,on_lost=None):
        keeper=asyncio.create_task(self._keep_lease(on_lost))
        try:
            await self._run(on_lost)
        finally:
            keeper.cancel()
            with suppress(asyncio.CancelledError):
                await keeper

    async def _run(self,on_lost):
        while True:
            try:
                if not self.ready:
                    if not await self.acquire():
                        self.error='Предыдущий экземпляр сервера завершает работу.'
                        await asyncio.sleep(3)
                        continue
                    await self.restore()
                    self.ready=True
                    self._loss_notified=False
                    self.changed()
                await self.flush()
            except asyncio.CancelledError:
                raise
            except SnapshotError as exc:
                self.error=str(exc)
                if not self.ready or self.deadline<=time.time()+10:
                    await self._lost(on_lost)
            except Exception as exc:
                logging.getLogger('story_cloud.storage').error('snapshot_cycle_failed exception=%s',type(exc).__name__)
                self.error='Облачное сохранение временно недоступно. Повторяем подключение.'
                await self._lost(on_lost)
            await asyncio.sleep(2)

    async def close(self):
        if self.ready:
            with suppress(SnapshotError):
                await self.flush()
            with suppress(SnapshotError):
                await self._request('DELETE','/internal/lease')
        await self.client.aclose()
