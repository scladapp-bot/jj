# -*- coding: utf-8 -*-

from telethon import TelegramClient, events
from colorama import Fore, Style, init
from groq import Groq
import json
import MetaTrader5 as mt5


import asyncio
import logging

logging.basicConfig(
    filename="trade_log.txt",
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

init(autoreset=True)

# ===============================
# 🔐 TELEGRAM API CREDENTIALS
# ===============================
api_id = 36251650
api_hash = "9b55a0232aaf63ca02af37f1a94fd519"
phone_number = "+2347082189833"  # <-- use your real number

TARGET = "@Abdulsamadahmad"
# ===============================

# ===============================
# 🤖 GROQ AI
# ===============================
groq_client = Groq(api_key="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")

def init_mt5():
    login = 298451558              # your Exness account number
    password = "Aaaa111@"    # your MT5 password
    server = "Exness-MT5Trial9"     # or Exness-MT5Trial

    if not mt5.initialize(login=login, password=password, server=server):
        print("MT5 login failed:", mt5.last_error())
        return False

    return True



def get_symbol_data(symbol):
    exness_symbol = symbol + "m"

    if not init_mt5():
        return None

    # Make sure symbol is visible in Market Watch
    if not mt5.symbol_select(exness_symbol, True):
        print(f"Failed to select {exness_symbol}")
        mt5.shutdown()
        return None

    symbol_info = mt5.symbol_info(exness_symbol)
    tick = mt5.symbol_info_tick(exness_symbol)
    account_info = mt5.account_info()

    if symbol_info is None or tick is None:
        print(f"Symbol data not available for {exness_symbol}")
        mt5.shutdown()
        return None

    spread_price = tick.ask - tick.bid
    spread_points = spread_price / symbol_info.point

        # --- PIP CALCULATION SECTION ---

    tick_size = symbol_info.trade_tick_size
    tick_value = symbol_info.trade_tick_value
    point = symbol_info.point
    digits = symbol_info.digits

    # Auto detect pip size
    if digits == 5 or digits == 3:
        pip_size = point * 10
    else:
        pip_size = point

    points_per_pip = pip_size / point

    spread_price = tick.ask - tick.bid
    spread_points = spread_price / point
    spread_pips = spread_price / pip_size

    pip_value = (pip_size / tick_size) * tick_value

    data = {
        "symbol": exness_symbol,
        "tick_size": tick_size,
        "point": point,
        "digits": digits,
        "bid": tick.bid,
        "ask": tick.ask,
        "spread_points": spread_points,
        "spread_price": spread_price,
        "spread_pips": spread_pips,
        "pip_size": pip_size,
        "points_per_pip": points_per_pip,
        "pip_value_per_lot": pip_value,
        "balance": account_info.balance if account_info else None
    }


    mt5.shutdown()
    return data


def classify_signal(message_text):
    prompt = f"""
    You are a strict forex trading message classifier.

    You must classify the message into ONE of these 4 types:

    1) new_signal
    2) close_full
    3) close_partial
    4) none

    You MUST return ONLY ONE of the following JSON structures.

    If new_signal:

    {{
    "type": "new_signal",
    "issignal": true,
    "symbol": "string",
    "direction": "buy or sell",
    "entry": "number or market or null",
    "stop_loss": "number",
    "take_profits": ["number"]
    }}

    If close_full:

    {{
    "type": "close_full",
    "issignal": false,
    "symbol": "string or null"
    }}

    If close_partial:

    {{
    "type": "close_partial",
    "issignal": false,
    "symbol": "string or null"
    }}

    If none:

    {{
    "type": "none",
    "issignal": false,
    "symbol": null
    }}

    Rules:
    - Output STRICT JSON only.
    - No explanations.
    - No extra text.
    - "type" field is mandatory.
    - Do NOT mix fields between types.
    - Direction must be lowercase buy or sell.
    - For new_signal:
        - symbol, direction and stop_loss are mandatory.
        - take_profits must be an array with one or more values.
        - If entry is missing assume "market".
    - Detect close full phrases like:
        "close trade", "close now", "exit trade", or others that say close the trade
    - Detect close partial phrases like:
        "close partial", "partial close", "secure partial" or other u think means close partial
    - For close messages, symbol is OPTIONAL.
    - If symbol is not mentioned in close messages, return "symbol": null.

    Message:
    \"\"\"{message_text}\"\"\"
    """

    completion = groq_client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[
            {"role": "system", "content": "You output only strict JSON."},
            {"role": "user", "content": prompt}
        ],
        temperature=0,
    )

    return completion.choices[0].message.content

def evaluate_trade(signal, symbol_data):

    try:
        direction = signal["direction"]
        sl = float(signal["stop_loss"])

        bid = symbol_data["bid"]
        ask = symbol_data["ask"]
        spread_pips = symbol_data["spread_pips"]
        pip_size = symbol_data["pip_size"]

        entry_price = ask if direction == "buy" else bid

        # -----------------------------
        # Validate SL side
        # -----------------------------
        if direction == "buy" and sl >= entry_price:
            return {"take_trade": False, "reason": "Invalid SL for BUY"}

        if direction == "sell" and sl <= entry_price:
            return {"take_trade": False, "reason": "Invalid SL for SELL"}

        # -----------------------------
        # Calculate SL distance
        # -----------------------------
        if direction == "buy":
            sl_distance_price = entry_price - sl
        else:
            sl_distance_price = sl - entry_price

        sl_distance_pips = sl_distance_price / pip_size

        if sl_distance_pips <= 0:
            return {"take_trade": False, "reason": "SL distance invalid"}

        # -----------------------------
        # Minimum SL distance filter
        # -----------------------------
        if sl_distance_pips < 5:
            return {"take_trade": False, "reason": "SL too tight"}

        # -----------------------------
        # Maximum SL safety cap
        # -----------------------------
        if sl_distance_pips > 300:
            return {"take_trade": False, "reason": "SL too large"}

        # -----------------------------
        # Spread filter
        # Reject if spread > 30% of SL distance
        # -----------------------------
        if spread_pips > (sl_distance_pips * 0.3):
            return {"take_trade": False, "reason": "Spread too large"}

        # -----------------------------
        # Late entry filter
        # Reject if price already moved more than 1R from SL
        # -----------------------------
        if direction == "buy":
            moved_pips = (entry_price - sl) / pip_size
        else:
            moved_pips = (sl - entry_price) / pip_size

        if moved_pips > sl_distance_pips * 1.2:
            return {"take_trade": False, "reason": "Entry too late"}

        # -----------------------------
        # If all checks pass
        # -----------------------------
        return {"take_trade": True, "reason": "Valid setup"}

    except Exception as e:
        return {"take_trade": False, "reason": f"Evaluation error: {str(e)}"}


def calculate_tp_and_lot(signal, symbol_data):

    balance = symbol_data["balance"]
    pip_value_per_lot = symbol_data["pip_value_per_lot"]
    point = symbol_data["point"]
    pip_size = symbol_data["pip_size"]
    bid = symbol_data["bid"]
    ask = symbol_data["ask"]

    direction = signal["direction"]
    sl = float(signal["stop_loss"])
    tps = [float(tp) for tp in signal["take_profits"]]

    # -----------------------------
    # Determine Entry Price
    # -----------------------------
    entry_price = ask if direction == "buy" else bid

    # -----------------------------
    # Calculate SL Distance
    # -----------------------------
    if direction == "buy":
        sl_distance_price = entry_price - sl
    else:
        sl_distance_price = sl - entry_price

    sl_distance_pips = sl_distance_price / pip_size

    # -----------------------------
    # Calculate 2R TP
    # -----------------------------
    two_r_distance_pips = sl_distance_pips * 2
    two_r_price_distance = two_r_distance_pips * pip_size

    if direction == "buy":
        two_r_tp = entry_price + two_r_price_distance
    else:
        two_r_tp = entry_price - two_r_price_distance

    highest_signal_tp = max(tps) if direction == "buy" else min(tps)

    # -----------------------------
    # Choose TP
    # -----------------------------
    if direction == "buy":
        used_tp = min(two_r_tp, highest_signal_tp)
    else:
        used_tp = max(two_r_tp, highest_signal_tp)

    # -----------------------------
    # Lot Size (5% Risk)
    # -----------------------------
    risk_money = balance * 0.05

    lot_size = risk_money / (sl_distance_pips * pip_value_per_lot)

    return {
        "entry_price": entry_price,
        "used_tp": round(used_tp, 3),
        "lot_size": round(lot_size, 2),
        "sl_distance_pips": sl_distance_pips
    }


def place_trade(signal, decision):
    try:
        if not init_mt5():
            logging.error("MT5 initialization failed")
            print("MT5 initialization failed")
            return False

        symbol = signal["symbol"] + "m"
        direction = signal["direction"].lower()
        lot = float(decision["lot_size"])
        sl = float(signal["stop_loss"])
        tp = float(decision["used_tp"])

        logging.info(f"Preparing trade: {symbol} | {direction} | lot={lot} | SL={sl} | TP={tp}")

        if not mt5.symbol_select(symbol, True):
            logging.error(f"Failed to select symbol {symbol}")
            print("Failed to select symbol")
            return False

        symbol_info = mt5.symbol_info(symbol)
        tick = mt5.symbol_info_tick(symbol)

        if symbol_info is None or tick is None:
            logging.error("Symbol info or tick data unavailable")
            print("Symbol info unavailable")
            return False

        # Determine price and order type
        if direction == "buy":
            price = tick.ask
            order_type = mt5.ORDER_TYPE_BUY
        else:
            price = tick.bid
            order_type = mt5.ORDER_TYPE_SELL

        # -----------------------------
        # Validate & Adjust Lot Size
        # -----------------------------
        lot = max(symbol_info.volume_min, min(lot, symbol_info.volume_max))
        lot = round(lot / symbol_info.volume_step) * symbol_info.volume_step

        if lot <= 0:
            logging.error("Invalid lot size after adjustment")
            print("Invalid lot size")
            return False

        logging.info(f"Adjusted lot size: {lot}")

        # -----------------------------
        # Validate Stop Distance
        # -----------------------------
        min_stop_points = symbol_info.trade_stops_level
        point = symbol_info.point
        min_stop_distance = min_stop_points * point

        logging.info(f"Broker minimum stop distance: {min_stop_distance}")

        if direction == "buy":
            if (price - sl) < min_stop_distance:
                logging.error("SL too close for BUY")
                print("SL too close to price")
                return False
            if (tp - price) < min_stop_distance:
                logging.error("TP too close for BUY")
                print("TP too close to price")
                return False
        else:
            if (sl - price) < min_stop_distance:
                logging.error("SL too close for SELL")
                print("SL too close to price")
                return False
            if (price - tp) < min_stop_distance:
                logging.error("TP too close for SELL")
                print("TP too close to price")
                return False

        # -----------------------------
        # Build Base Request
        # -----------------------------
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": lot,
            "type": order_type,
            "price": price,
            "sl": sl,
            "tp": tp,
            "deviation": 100,  # Gold needs larger deviation
            "magic": 123456,
            "comment": "AI Trade",
            "type_time": mt5.ORDER_TIME_GTC,
        }

        # -----------------------------
        # Try Supported Filling Modes
        # -----------------------------
        filling_modes = [
            mt5.ORDER_FILLING_IOC,
            mt5.ORDER_FILLING_RETURN,
            mt5.ORDER_FILLING_FOK
        ]

        for mode in filling_modes:
            request["type_filling"] = mode
            logging.info(f"Trying filling mode: {mode}")
            print(f"Trying filling mode: {mode}")

            result = mt5.order_send(request)

            if result is None:
                logging.error("order_send returned None")
                print("Order send returned None")
                continue

            logging.info(f"MT5 Response: {result}")

            if result.retcode == mt5.TRADE_RETCODE_DONE:
                logging.info(f"Trade executed successfully. Ticket: {result.order}")
                print("Trade placed successfully ✅")
                print("Ticket:", result.order)
                return True
            else:
                logging.warning(f"Filling mode {mode} failed. Retcode: {result.retcode}")
                logging.warning(f"Broker comment: {result.comment}")
                print("Retcode:", result.retcode)
                print("Broker comment:", result.comment)

        print("All filling modes failed ❌")
        logging.error("All filling modes failed")
        return False

    except Exception as e:
        logging.exception("Exception during trade placement")
        print("Exception placing trade:", e)
        return False

    finally:
        mt5.shutdown()


async def main():
    print("Starting Telegram client...")

    client = TelegramClient("session_name", api_id, api_hash)

    await client.start(phone=phone_number)

    print(Fore.GREEN + "Logged in successfully")
    print(Fore.GREEN + f"Listening for messages from {TARGET}")
    print(Fore.GREEN + "Waiting for messages...\n")

    @client.on(events.NewMessage(chats=TARGET))
    async def handler(event):
        sender = await event.get_sender()

        print(Fore.GREEN + "New Message Received")
        print(Fore.GREEN + f"From: {sender.username if sender.username else sender.id}")
        print(Fore.GREEN + f"Text: {event.text}")
        print(Fore.GREEN + "-" * 50)

        ai_response = classify_signal(event.text)

        try:
            parsed = json.loads(ai_response)
            print(Fore.CYAN + f"AI Result: {parsed}")
            if parsed.get("type") == "new_signal":
                symbol_data = get_symbol_data(parsed["symbol"])

                if symbol_data:
                    print(Fore.YELLOW + f"Broker Symbol: {symbol_data['symbol']}")
                    print(Fore.YELLOW + f"Tick Size: {symbol_data['tick_size']}")
                    print(Fore.YELLOW + f"Point: {symbol_data['point']}")
                    print(Fore.YELLOW + f"digits: {symbol_data['digits']}")
                    print(Fore.YELLOW + f"spread_points: {symbol_data['spread_points']}")
                    print(Fore.YELLOW + f"spread_price: {symbol_data['spread_price']}")
                    print(Fore.YELLOW + f"Account Balance: {symbol_data['balance']}")
                    print(Fore.YELLOW + f"Pip Size: {symbol_data['pip_size']}")
                    print(Fore.YELLOW + f"Points per Pip: {symbol_data['points_per_pip']}")
                    print(Fore.YELLOW + f"Spread (pips): {symbol_data['spread_pips']}")
                    print(Fore.YELLOW + f"Pip Value (1 lot): ${symbol_data['pip_value_per_lot']}")

                ai_decision_raw = evaluate_trade(parsed, symbol_data)

                try:
                    decision = json.loads(ai_decision_raw)

                    if decision["take_trade"]:
                        calc = calculate_tp_and_lot(parsed, symbol_data)

                        parsed["entry_price"] = calc["entry_price"]
                        decision["lot_size"] = calc["lot_size"]
                        decision["used_tp"] = calc["used_tp"]

                        print(Fore.GREEN + "AI Approved Trade ✅")
                        print(Fore.GREEN + f"Lot Size: {decision['lot_size']}")
                        print(Fore.GREEN + f"TP Used: {decision['used_tp']}")

                        success = place_trade(parsed, decision)

                        if success:
                            print(Fore.GREEN + "Live order executed 🚀")
                        else:
                            print(Fore.RED + "Order execution failed ❌")
                    else:
                        print(Fore.RED + f"AI Rejected Trade ❌")
                        print(Fore.RED + f"Reason: {decision['reason']}")

                except Exception as e:
                    print("Error:", e)
                    print(Fore.RED + "AI returned invalid decision JSON")
                    print(ai_decision_raw)
                    logging.exception("Error occurred")


        except:
            print(Fore.RED + "AI returned invalid JSON")
            print(ai_response)

    await client.run_until_disconnected()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nBot stopped")
