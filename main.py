import os
import uuid
import html
import re
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes
from google.cloud import dialogflowcx_v3 as dialogflow
from google.cloud.dialogflowcx_v3.types import session as df_session
from google.protobuf import struct_pb2
from google.api_core.client_options import ClientOptions
from google.cloud import translate_v2 as translate

LANG_MAP = {
    "Ukrainian": "uk",
    "Spanish": "es",
    "French": "fr"
}

user_sessions = {}
user_levels = {}
user_languages = {}
user_last_message = {}

async def get_cx_response(user_id: int, text: str) -> str:
    session_id = user_sessions.get(user_id)
    
    current_memory = {}
    
    if user_levels.get(user_id) != "quiz":
        current_memory["english_level"] = user_levels.get(user_id)

    if user_levels.get(user_id) == "advanced":
        current_memory["native_language"] = "English"
    elif user_id in user_languages:
        current_memory["native_language"] = user_languages.get(user_id)
        
    api_endpoint = f"{GOOGLE_LOCATION_ID}-dialogflow.googleapis.com"
    client_options = ClientOptions(api_endpoint=api_endpoint)
    client = dialogflow.SessionsAsyncClient(client_options=client_options)
    session_path = f"projects/{GOOGLE_PROJECT_ID}/locations/{GOOGLE_LOCATION_ID}/agents/{GOOGLE_AGENT_ID}/sessions/{session_id}"
    
    params = struct_pb2.Struct()
    params.update(current_memory)
    
    query_input = dialogflow.QueryInput(
        text=dialogflow.TextInput(text=text), 
        language_code=LANGUAGE_CODE
    )
    
    request = dialogflow.DetectIntentRequest(
        session=session_path,
        query_input=query_input,
        query_params=dialogflow.QueryParameters(parameters=params)
    )
    
    response = await client.detect_intent(request=request)
    
    returned_params = response.query_result.parameters
    if "english_level" in returned_params:
        level_val = returned_params["english_level"]
        if hasattr(level_val, 'string_value') and level_val.string_value:
            user_levels[user_id] = level_val.string_value.lower()
        elif isinstance(level_val, str):
            user_levels[user_id] = level_val.lower()

    reply_text = []
    for message in response.query_result.response_messages:
        if message.text:
            reply_text.append("".join(message.text.text))
            
    return "\n".join(reply_text) if reply_text else "..."

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    user_sessions[user_id] = str(uuid.uuid4())
    user_levels.pop(user_id, None)
    user_languages.pop(user_id, None)
    user_last_message.pop(user_id, None)
    
    keyboard = [
        [
            InlineKeyboardButton("Beginner", callback_data="level_beginner"),
            InlineKeyboardButton("Intermediate", callback_data="level_intermediate"),
            InlineKeyboardButton("Advanced", callback_data="level_advanced"),
        ],
        [
            InlineKeyboardButton("🔍 Take Placement Quiz", callback_data="level_quiz")
        ]
    ]
    await update.message.reply_text(
        "Step 1: Choose your English level or take a test:",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    data = query.data

    if data.startswith("level_"):
        user_levels[user_id] = data.split("_")[1]
        
        keyboard = [[
            InlineKeyboardButton("Ukrainian 🇺🇦", callback_data="lang_Ukrainian"),
            InlineKeyboardButton("Spanish 🇪🇸", callback_data="lang_Spanish"),
            InlineKeyboardButton("French 🇫🇷", callback_data="lang_French"),
        ]]
        await query.edit_message_text(
            text="Step 2: Choose your native language for explanations:",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    
    elif data.startswith("lang_"):
        user_languages[user_id] = data.split("_")[1]
        
        if user_levels[user_id] == "quiz":
            await query.edit_message_text(
                text=f"Configuration complete!\nNative Language: *{user_languages[user_id]}*\n\nSending you to the Placement Quiz now...",
                parse_mode="Markdown"
            )
            await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
            answer = await get_cx_response(user_id, "START_PLACEMENT_QUIZ")
            
            user_last_message[user_id] = answer
            keyboard = [[InlineKeyboardButton("🔄 Translate", callback_data="translate_last")]]
            
            await context.bot.send_message(
                chat_id=update.effective_chat.id, 
                text=answer,
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        else:
            level = user_levels[user_id].capitalize()
            lang = user_languages[user_id]
            
            await query.edit_message_text(
                text=f"Configuration complete!\nLevel: *{level}*\nNative Language: *{lang}*\n\nInitializing agent...",
                parse_mode="Markdown"
            )
            
            await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
            
            if level.lower() == "advanced":
                init_msg = (
                    "SYSTEM_INIT: Let's start a brand new practice session. "
                    "I am an Advanced English student. You must provide all corrections and explanations strictly in English. "
                    "Please introduce yourself, ask what I want to practice, and DO NOT mention any placement quizzes."
                )
            else:
                init_msg = (
                    f"SYSTEM_INIT: Let's start a brand new practice session. "
                    f"My English level is {level}. It is critical that you provide all grammar hints and corrections strictly in {lang}. "
                    "Please introduce yourself, ask what I want to practice, and DO NOT mention any placement quizzes."
                )
                
            agent_greeting = await get_cx_response(user_id, init_msg)
            
            user_last_message[user_id] = agent_greeting
            
            keyboard = [[InlineKeyboardButton("🔄 Translate", callback_data="translate_last")]]
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                text=agent_greeting,
                reply_markup=InlineKeyboardMarkup(keyboard)
            )

    elif data == "translate_last":
        text_to_translate = user_last_message.get(user_id)
        native_lang = user_languages.get(user_id)
        
        if not text_to_translate or not native_lang:
            await query.message.reply_text("Translation is currently unavailable.")
            return

        target_lang_code = LANG_MAP.get(native_lang, "en")
        
        if target_lang_code == "en":
            await query.message.reply_text("🌍 The conversation is set to English only!")
            return
        
        await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
        
        translate_client = translate.Client()
        
        result = translate_client.translate(
            text_to_translate, 
            target_language=target_lang_code,
            source_language="en",
            format_="html"
        )
        
        translated_text = html.unescape(result["translatedText"])
        
        await query.message.reply_text(
                    f"🌍 {translated_text}",
                    parse_mode="HTML"
                )
        
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    if user_id not in user_levels or user_id not in user_languages:
        await update.message.reply_text("Please /start and complete the setup first.")
        return
        
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    raw_answer = await get_cx_response(user_id, update.message.text)
    
    formatted_answer = format_to_html(raw_answer)
    user_last_message[user_id] = formatted_answer 
    
    keyboard = [[InlineKeyboardButton("🔄 Translate", callback_data="translate_last")]]
    
    await update.message.reply_text(
        formatted_answer,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="HTML"
    )

async def start_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    
    if user_id not in user_levels or user_id not in user_languages:
        await update.message.reply_text("Please /start and complete the setup first before taking a training quiz.")
        return

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    
    answer = await get_cx_response(user_id, "START_TRAINING_QUIZ")
    
    user_last_message[user_id] = answer
    keyboard = [[InlineKeyboardButton("🔄 Translate", callback_data="translate_last")]]
    
    await update.message.reply_text(
        answer,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

def format_to_html(text: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    
    text = re.sub(r'\*\*(.*?)\*\*', r'<b>\1</b>', text, flags=re.DOTALL)
    
    text = re.sub(r'`([^`]+)`', r'<code>\1</code>', text)
    
    return text

def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("quiz", start_quiz))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.run_polling()

if __name__ == "__main__":
    main()