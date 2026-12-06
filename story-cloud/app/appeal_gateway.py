"""Narrow MTProto access to the official, verified SpamBot only."""
from telethon import functions, types
import re

from .account_access import AccountAccessError
from .account_appeal import APPEAL_TEXT, NAVIGATION


def same_peer(peer,expected):
    return (isinstance(peer,types.InputPeerUser) and expected is not None
            and peer.user_id==expected.user_id and peer.access_hash==expected.access_hash)


def request_allowed(gateway,request):
    if request is not getattr(gateway,'_appeal_request',None):return False
    if isinstance(request,functions.contacts.ResolveUsernameRequest):
        return request.username=='SpamBot'
    peer=getattr(gateway,'_appeal_peer',None)
    if (not peer or (peer.user_id,peer.access_hash)!=getattr(gateway,'_verified_appeal_peer',None)):return False
    if not same_peer(getattr(request,'peer',None),peer):return False
    if isinstance(request,functions.messages.GetHistoryRequest):return 0<request.limit<=20
    if isinstance(request,functions.messages.SendMessageRequest):
        return (request.message in ({'/start',APPEAL_TEXT}|NAVIGATION|set(getattr(gateway,'_appeal_navigation',())))
                and not request.reply_markup and not request.entities and not request.send_as
                and not request.allow_paid_stars)
    if isinstance(request,functions.messages.StartBotRequest):
        return (request.bot.user_id==peer.user_id and request.bot.access_hash==peer.access_hash
                and request.start_param==getattr(gateway,'_appeal_parameter',None))
    if isinstance(request,functions.messages.GetBotCallbackAnswerRequest):
        return (request.msg_id,request.data)==getattr(gateway,'_appeal_callback',None)
    return False


class AppealGateway:
    async def _official_appeal_call(self,request,peer=None):
        client=await self.client_for_account(for_recovery=True)
        self._appeal_peer=peer
        self._appeal_request=request
        try:
            if not request_allowed(self,request):
                raise AccountAccessError('APPEAL_TARGET_INVALID','Автоматическое обращение допускается только к официальному @SpamBot.')
            return await client(request)
        finally:
            self._appeal_request=None
            self._appeal_peer=None
            self._appeal_navigation=()
            self._appeal_callback=None
            self._appeal_parameter=None

    async def appeal_resolve(self):
        result=await self._official_appeal_call(functions.contacts.ResolveUsernameRequest('SpamBot'))
        peer=getattr(result,'peer',None)
        user=next((u for u in getattr(result,'users',[]) if isinstance(u,types.User)
                   and isinstance(peer,types.PeerUser) and u.id==peer.user_id),None)
        if not (user and user.bot and user.verified and not user.deleted
                and (user.username or '').casefold()=='spambot' and user.access_hash is not None):
            raise AccountAccessError('APPEAL_BOT_UNVERIFIED','Telegram не подтвердил подлинность официального @SpamBot.',
                                     'Сообщения не отправлены. Откройте официальную апелляцию лично.')
        self._verified_appeal_peer=(user.id,user.access_hash)
        return types.InputPeerUser(user.id,user.access_hash)

    async def appeal_history(self,peer):
        result=await self._official_appeal_call(functions.messages.GetHistoryRequest(
            peer=peer,offset_id=0,offset_date=None,add_offset=0,limit=20,max_id=0,min_id=0,hash=0),peer)
        messages=[]
        for m in getattr(result,'messages',[]):
            if not isinstance(m,types.Message) or not isinstance(m.peer_id,types.PeerUser) or m.peer_id.user_id!=peer.user_id:continue
            buttons=[]
            for row in getattr(getattr(m,'reply_markup',None),'rows',[]):
                for b in row.buttons:
                    if isinstance(b,types.KeyboardButton):buttons.append({'kind':'text','text':b.text})
                    elif isinstance(b,types.KeyboardButtonCallback):buttons.append({'kind':'callback','text':b.text,'data':b.data.hex()})
            messages.append({'id':m.id,'out':bool(m.out),'text':m.message or '', 'buttons':buttons})
        return messages

    async def appeal_send(self,peer,action,random_id):
        kind=action['kind']
        if kind=='start':
            parameter=action.get('parameter','')
            if parameter:
                if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',parameter):raise AccountAccessError('APPEAL_STEP_UNSUPPORTED','Некорректный параметр официальной апелляции.')
                self._appeal_parameter=parameter
                request=functions.messages.StartBotRequest(bot=types.InputUser(peer.user_id,peer.access_hash),
                    peer=peer,random_id=random_id,start_param=parameter)
            else:request=functions.messages.SendMessageRequest(peer=peer,message='/start',random_id=random_id,no_webpage=True)
        elif kind=='appeal' and action['value']==APPEAL_TEXT:
            request=functions.messages.SendMessageRequest(peer=peer,message=APPEAL_TEXT,random_id=random_id,no_webpage=True)
        elif kind=='navigate' and action['value']['text'].strip().casefold() in NAVIGATION:
            button=action['value']
            if button['kind']=='callback':
                data=bytes.fromhex(button['data'])
                self._appeal_callback=(action['message_id'],data)
                request=functions.messages.GetBotCallbackAnswerRequest(peer=peer,msg_id=action['message_id'],data=data)
            else:
                self._appeal_navigation=(button['text'],)
                request=functions.messages.SendMessageRequest(peer=peer,message=button['text'],random_id=random_id,no_webpage=True)
        else:raise AccountAccessError('APPEAL_STEP_UNSUPPORTED','Этот шаг апелляции требует вашего ответа в Telegram.')
        result=await self._official_appeal_call(request,peer)
        if kind=='navigate' and action['value']['kind']=='callback':
            if not isinstance(result,types.messages.BotCallbackAnswer):raise ConnectionError('Appeal callback not acknowledged')
            # Callback alerts can contain a challenge, denial or personal question.
            if result.message:return result.message[:2000]
        elif not (isinstance(result,types.UpdateShortSentMessage) or any(
                isinstance(u,types.UpdateMessageID) and u.random_id==random_id
                for u in getattr(result,'updates',[]))):
            raise ConnectionError('Appeal send not acknowledged')
        return ''
