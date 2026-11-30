from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.conf import settings
from openai import OpenAI
import json
from .models import AIAgent, ChatSession, ChatMessage

# ==========================================
# 1. 智能体大厅
# ==========================================
@login_required
def agent_list(request):
    agents = AIAgent.objects.filter(user=request.user)
    return render(request, 'ai_chat/agent_list.html', {'agents': agents})


# ==========================================
# 2. 创建智能体
# ==========================================
@login_required
def create_agent(request):
    if request.method == 'POST':
        name = request.POST.get('name')
        system_prompt = request.POST.get('system_prompt')
        greeting = request.POST.get('greeting', '你好，我是你的专属 AI。')
        api_key = request.POST.get('api_key', '')
        
        # 接收角色卡的高级隐藏字段
        description = request.POST.get('description', '')
        personality = request.POST.get('personality', '')
        mes_example = request.POST.get('mes_example', '')
        
        # 解析世界书 JSON
        character_book_str = request.POST.get('character_book', '')
        character_book = None
        if character_book_str:
            try:
                character_book = json.loads(character_book_str)
            except:
                pass

        agent = AIAgent(
            user=request.user,
            name=name,
            system_prompt=system_prompt,
            greeting=greeting,
            api_key=api_key,
            description=description,
            personality=personality,
            mes_example=mes_example,
            character_book=character_book,
            avatar=request.FILES.get('avatar'),
            portrait=request.FILES.get('portrait'),
            temperature=0.8 
        )
        agent.save()
        return redirect('ai_chat:agent_list')

    return render(request, 'ai_chat/create_agent.html')


# ==========================================
# 3. 编辑智能体
# ==========================================
@login_required
def edit_agent(request, agent_id):
    agent = get_object_or_404(AIAgent, id=agent_id, user=request.user)
    
    if request.method == 'POST':
        agent.name = request.POST.get('name')
        agent.system_prompt = request.POST.get('system_prompt')
        agent.greeting = request.POST.get('greeting', '你好，我是你的专属 AI。')
        agent.temperature = request.POST.get('temperature', 0.8)
        agent.max_tokens = request.POST.get('max_tokens', 2048)
        agent.api_key = request.POST.get('api_key', '')
        
        if request.FILES.get('avatar'):
            agent.avatar = request.FILES.get('avatar')
        if request.FILES.get('portrait'):
            agent.portrait = request.FILES.get('portrait')
            
        agent.save()
        return redirect('ai_chat:agent_list')

    return render(request, 'ai_chat/edit_agent.html', {'agent': agent})


# ==========================================
# 4. 删除智能体
# ==========================================
@login_required
def delete_agent(request, agent_id):
    agent = get_object_or_404(AIAgent, id=agent_id, user=request.user)
    if request.method == 'POST':
        agent.delete()
        return redirect('ai_chat:agent_list')
    return JsonResponse({'status': 'error', 'msg': '仅支持 POST 请求'}, status=400)


# ==========================================
# 5. 聊天室页面
# ==========================================
@login_required
def chat_room(request, agent_id):
    agent = get_object_or_404(AIAgent, id=agent_id, user=request.user)
    
    session, created = ChatSession.objects.get_or_create(
        user=request.user, agent=agent, defaults={'title': f"与 {agent.name} 的专属对话"}
    )
    
    chat_messages = session.messages.order_by('-created_at')[:50]
    chat_messages = reversed(chat_messages)
    
    return render(request, 'ai_chat/chat.html', {
        'agent': agent, 'session': session, 'chat_messages': chat_messages,
    })


# ==========================================
# 6. 清空聊天记录
# ==========================================
@login_required
def clear_chat(request, agent_id):
    if request.method == 'POST':
        agent = get_object_or_404(AIAgent, id=agent_id, user=request.user)
        session = ChatSession.objects.filter(user=request.user, agent=agent).first()
        if session:
            session.messages.all().delete()
            session.delete()
        return JsonResponse({'status': 'success'})
    return JsonResponse({'status': 'error'}, status=400)


# ==========================================
# 7. 核心：发送消息（非流式 + 终极 Prompt）
# ==========================================
@login_required
def send_message(request):
    if request.method == 'POST':
        data = json.loads(request.body)
        agent_id = data.get('agent_id')
        user_text = data.get('message')
        
        agent = get_object_or_404(AIAgent, id=agent_id, user=request.user)
        session, created = ChatSession.objects.get_or_create(
            user=request.user, agent=agent, defaults={'title': f"与 {agent.name} 的专属对话"}
        )
            
        ChatMessage.objects.create(session=session, role='user', content=user_text)

        prompt_parts = []
        
        # (1) 基础角色设定
        if agent.name: 
            prompt_parts.append(f"你的名字是：{agent.name}")
        if hasattr(agent, 'description') and agent.description: 
            prompt_parts.append(f"【外貌与背景】\n{agent.description}")
        if hasattr(agent, 'personality') and agent.personality: 
            prompt_parts.append(f"【性格特点】\n{agent.personality}")
        if hasattr(agent, 'scenario') and agent.scenario: 
            prompt_parts.append(f"【当前场景】\n{agent.scenario}")
        if agent.system_prompt:
            prompt_parts.append(f"【核心设定】\n{agent.system_prompt}")
            
        # (2) 对话示例
        if hasattr(agent, 'mes_example') and agent.mes_example:
            prompt_parts.append(f"【对话示例（请严格模仿这种语气）】\n{agent.mes_example}")
            
        # (3) 知识边界控制
        if hasattr(agent, 'character_book') and agent.character_book:
            try:
                lore_entries = agent.character_book.get('entries', [])
                lore_texts = []
                for entry in lore_entries:
                    keys = entry.get('keys', [])
                    content = entry.get('content', '')
                    if content:
                        lore_texts.append(f"关于[{','.join(keys)}]：{content}")
                if lore_texts:
                    prompt_parts.append("【世界观背景知识（你只了解这些）】\n" + "\n".join(lore_texts))
            except Exception:
                pass

        # 🌟 (4) 真人感、多句拆分、主动对话约束
        hidden_constraints = """
        (注意：以下是你必须绝对遵守的系统级底层规则，优先级高于一切)
        1. 你现在是一个真实存在的“人类”，正在使用手机和对方聊天。你不是AI。
        2. 你的回复风格必须极度像真人：口语化、简短、自然。
        3. 【禁止动作描写】：绝对不要使用任何括号（无论是圆括号、方括号还是星号）来描写动作、神态或心理活动。例如，不要写“（微笑）”、“（叹气）”、“*点头*”。你只需直接输出你要说的话。
        4. 【连发消息规则】：你可以用特殊符号 `[SPLIT]` 将几句话隔开。例如：“今天去吃火锅了[SPLIT]太辣了[SPLIT]下次不去了”。
        5. 【主动对话规则】：如果收到 `[系统指令：用户很久没说话了...]`，请直接主动找话题。
        6. 【重要边界】：不懂的问题直接说“不知道”，绝不长篇大论。
        7. 死死记住你的名字和性格设定，绝对不能出戏。
        """
        
        # 严格按照 Python 缩进拼接
        prompt_parts.append(hidden_constraints)
        final_system_prompt = "\n\n".join(prompt_parts)

        # 组装上下文
        db_messages = ChatMessage.objects.filter(session=session).order_by('-created_at')[:10]
        db_messages = reversed(db_messages)
        
        messages = [{"role": "system", "content": final_system_prompt}]
        for msg in db_messages: 
            messages.append({"role": msg.role, "content": msg.content})

        api_key = agent.api_key if agent.api_key else settings.AI_DEFAULT_API_KEY
        client = OpenAI(api_key=api_key, base_url=settings.AI_BASE_URL)

        try:
            response = client.chat.completions.create(
                model=settings.AI_MODEL_NAME,
                messages=messages,
                temperature=agent.temperature,
                max_tokens=agent.max_tokens
            )
            full_reply = response.choices[0].message.content
            
            if full_reply:
                ChatMessage.objects.create(session=session, role='assistant', content=full_reply)
                session.save()
                return JsonResponse({'status': 'success', 'reply': full_reply})
            else:
                return JsonResponse({'status': 'error', 'message': 'AI 没有返回内容'})

        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)})

    return JsonResponse({'status': 'error'}, status=400)