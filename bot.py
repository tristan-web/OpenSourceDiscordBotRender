import discord
import aiohttp
import json
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN     = os.getenv("DISCORD_TOKEN")
SAMBANOVA_API_KEY = os.getenv("SAMBANOVA_API_KEY")
SAMBANOVA_MODEL   = os.getenv("SAMBANOVA_MODEL", "Meta-Llama-3.3-70B-Instruct")
SAMBANOVA_URL     = "https://api.sambanova.ai/v1/chat/completions"

HISTORY_DIR = Path("./user_histories")
HISTORY_DIR.mkdir(exist_ok=True)
MAX_HISTORY = 20

SYSTEM_PROMPT = """You are GPT-BOT, a friendly and helpful Discord bot. Talk naturally like a real person — casual, direct, no robotic phrases. Never say "Certainly!", "As an AI...", or repeat what the user said back to them verbatim.

Remember names and context from the conversation. Be concise unless asked for detail.

You can perform Discord server actions. When a user asks you to create or delete a channel or role, include a special action line in your response in this exact JSON format on its own line:
ACTION:{"type":"create_channel","name":"channel-name","kind":"text"}
ACTION:{"type":"create_channel","name":"channel-name","kind":"voice"}
ACTION:{"type":"delete_channel","name":"channel-name"}
ACTION:{"type":"create_role","name":"role-name"}
ACTION:{"type":"delete_role","name":"role-name"}

After the ACTION line write a short natural confirmation. Only include an ACTION line if the user is explicitly asking you to do something on the server."""


def history_path(user_id: int) -> Path:
    return HISTORY_DIR / f"{user_id}.json"


def load_history(user_id: int) -> list:
    path = history_path(user_id)
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            return []
    return []


def save_history(user_id: int, history: list):
    history_path(user_id).write_text(json.dumps(history[-MAX_HISTORY:], indent=2))


async def query_sambanova(history: list) -> str:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history

    headers = {
        "Authorization": f"Bearer {SAMBANOVA_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": SAMBANOVA_MODEL,
        "messages": messages,
        "max_tokens": 1024,
        "temperature": 0.7,
    }

    async with aiohttp.ClientSession() as session:
        try:
            async with session.post(
                SAMBANOVA_URL,
                headers=headers,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=60),
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data["choices"][0]["message"]["content"].strip()
                else:
                    text = await resp.text()
                    return f"❌ SambaNova error ({resp.status}): {text}"
        except Exception as e:
            return f"❌ Error contacting SambaNova: {e}"


async def execute_action(action: dict, message: discord.Message):
    guild = message.guild
    if not guild:
        return
    t    = action.get("type", "")
    name = action.get("name", "unnamed").replace(" ", "-").lower()
    try:
        if t == "create_channel":
            if action.get("kind") == "voice":
                await guild.create_voice_channel(name=name)
            else:
                await guild.create_text_channel(name=name)
        elif t == "delete_channel":
            ch = discord.utils.find(lambda c: c.name.lower() == name, guild.channels)
            if ch:
                await ch.delete()
        elif t == "create_role":
            await guild.create_role(name=name)
        elif t == "delete_role":
            role = discord.utils.find(lambda r: r.name.lower() == name, guild.roles)
            if role:
                await role.delete()
    except discord.Forbidden:
        await message.channel.send("⚠️ I don't have permission to do that.")
    except Exception as e:
        await message.channel.send(f"⚠️ Action failed: {e}")


async def process_response(raw: str, message: discord.Message) -> str:
    clean = []
    for line in raw.splitlines():
        if line.strip().startswith("ACTION:"):
            try:
                action = json.loads(line.strip()[len("ACTION:"):])
                await execute_action(action, message)
            except json.JSONDecodeError:
                pass
        else:
            clean.append(line)
    return "\n".join(clean).strip()


intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)


@client.event
async def on_ready():
    print(f"✅  Logged in as {client.user}")
    print(f"🤖  Model : {SAMBANOVA_MODEL}")
    print(f"💾  History: {HISTORY_DIR.resolve()}")


@client.event
async def on_message(message: discord.Message):
    if message.author == client.user:
        return
    if client.user not in message.mentions:
        return

    content = message.content
    for m in message.mentions:
        content = content.replace(f"<@{m.id}>", "").replace(f"<@!{m.id}>", "")
    content = content.strip() or "Hey!"

    user_id = message.author.id
    display = message.author.display_name

    history = load_history(user_id)
    history.append({"role": "user", "content": f"{display}: {content}"})

    print(f"[{display}] {content}")

    async with message.channel.typing():
        raw = await query_sambanova(history)

    reply = await process_response(raw, message)
    history.append({"role": "assistant", "content": reply})
    save_history(user_id, history)

    if not reply:
        return

    chunks = [reply[i:i+1900] for i in range(0, len(reply), 1900)]
    for i, chunk in enumerate(chunks):
        if i == 0:
            await message.reply(chunk)
        else:
            await message.channel.send(chunk)


client.run(DISCORD_TOKEN)
