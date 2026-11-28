const KYIV_TZ = "Europe/Kyiv";
const ALL_GROUPS = [
  "1.1", "1.2",
  "2.1", "2.2",
  "3.1", "3.2",
  "4.1", "4.2",
  "5.1", "5.2",
  "6.1", "6.2",
];

function getKyivNowParts(dateObj = new Date()) {
  const formatter = new Intl.DateTimeFormat("en-GB", {
    timeZone: KYIV_TZ,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });

  const parts = Object.fromEntries(
    formatter
      .formatToParts(dateObj)
      .filter((p) => p.type !== "literal")
      .map((p) => [p.type, p.value])
  );

  const year = Number(parts.year);
  const month = Number(parts.month);
  const day = Number(parts.day);
  const hour = Number(parts.hour);
  const minute = Number(parts.minute);

  const dateStr = `${parts.day}.${parts.month}.${parts.year}`; // ДД.ММ.РРРР
  const kyivMinutesOfDay = hour * 60 + minute;

  return { year, month, day, hour, minute, dateStr, kyivMinutesOfDay };
}

function parseIntervalMinutes(intervalStr) {
  if (typeof intervalStr !== "string") return null;
  const match = intervalStr
    .trim()
    .match(/^(\d{1,2}):(\d{2})\s*[–\-—]\s*(\d{1,2}):(\d{2})/);
  if (!match) return null;

  const sh = Number(match[1]);
  const sm = Number(match[2]);
  const eh = Number(match[3]);
  const em = Number(match[4]);

  if (sh < 0 || sh > 23 || sm < 0 || sm > 59) return null;
  if (eh < 0 || eh > 24 || em < 0 || em > 59) return null;

  const startMin = sh * 60 + sm;
  let endMin = eh * 60 + em;

  if (endMin === 0 && startMin > 0) {
    endMin = 1440;
  }

  const startStr = `${String(sh).padStart(2, "0")}:${String(sm).padStart(2, "0")}`;
  const endStr = `${String(eh).padStart(2, "0")}:${String(em).padStart(2, "0")}`;

  return { startMin, endMin, startStr, endStr };
}

function extractIntervalsFromHtmlText(htmlOrText) {
  if (typeof htmlOrText !== "string") return [];
  const clean = htmlOrText.replace(/<[^>]+>/g, " ");
  const matches = [...clean.matchAll(/(\d{1,2}:\d{2})\s*[–\-—]\s*(\d{1,2}:\d{2})/g)];
  return matches.map((m) => `${m[1]} – ${m[2]}`);
}

async function sendTelegramMessage(env, chatId, text, replyMarkup = null) {
  if (!env.TELEGRAM_BOT_TOKEN) return false;
  const url = `https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`;
  const payload = {
    chat_id: String(chatId),
    text,
    parse_mode: "HTML",
  };
  if (replyMarkup) {
    payload.reply_markup = replyMarkup;
  }

  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

  if (!resp.ok) {
    const errText = await resp.text();
    console.error(`Telegram error for ${chatId}: ${resp.status} ${errText}`);
    return false;
  }
  return true;
}

async function editTelegramMessage(env, chatId, messageId, text, replyMarkup = null) {
  if (!env.TELEGRAM_BOT_TOKEN || !chatId || !messageId) return false;
  const url = `https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/editMessageText`;
  const payload = {
    chat_id: String(chatId),
    message_id: Number(messageId),
    text,
    parse_mode: "HTML",
  };
  if (replyMarkup) {
    payload.reply_markup = replyMarkup;
  }

  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

  if (!resp.ok) {
    const errText = await resp.text();
    console.error(`Telegram edit error for ${chatId}/${messageId}: ${resp.status} ${errText}`);
    return false;
  }
  return true;
}

async function answerCallbackQuery(env, callbackQueryId, text = "") {
  if (!env.TELEGRAM_BOT_TOKEN || !callbackQueryId) return;
  const url = `https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/answerCallbackQuery`;
  await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      callback_query_id: String(callbackQueryId),
      text,
      show_alert: false,
    }),
  }).catch((err) => console.error("answerCallbackQuery error:", err));
}

function buildGroupsKeyboard(subscribedGroups = []) {
  const activeSet = new Set(Array.isArray(subscribedGroups) ? subscribedGroups : []);
  const rows = [];

  for (let i = 0; i < ALL_GROUPS.length; i += 2) {
    const row = ALL_GROUPS.slice(i, i + 2).map((g) => {
      const mark = activeSet.has(g) ? "✅ " : "";
      return {
        text: `${mark}${g}`,
        callback_data: `toggle_group:${g}`,
      };
    });
    rows.push(row);
  }

  rows.push([
    { text: "💡 Мій графік", callback_data: "my_schedule" },
    { text: "📋 Усі черги", callback_data: "all_groups_info" },
  ]);

  return { inline_keyboard: rows };
}

async function triggerGitHubWorkflow(env) {
  const repo = env.GITHUB_REPO || "vpankiv06/loe-power-bot";
  const workflow = env.GITHUB_WORKFLOW || "monitor.yml";
  const ref = env.GITHUB_REF || "main";

  if (!env.GITHUB_TOKEN) {
    console.warn("GITHUB_TOKEN is not set; skipping workflow_dispatch.");
    return;
  }

  const url = `https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`;
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: "application/vnd.github+json",
      "Content-Type": "application/json",
      "User-Agent": "loe-bot-worker",
    },
    body: JSON.stringify({ ref }),
  });

  if (!resp.ok) {
    const errText = await resp.text();
    console.error(`GitHub dispatch error (${repo}/${workflow}): ${resp.status} ${errText}`);
  }
}

async function check15MinOutageReminders(env, nowObj = new Date()) {
  if (!env.LOE_KV || !env.TELEGRAM_BOT_TOKEN) return;

  const [lastStateRaw, usersRaw, schedulesRaw] = await Promise.all([
    env.LOE_KV.get("last_state", { type: "json" }),
    env.LOE_KV.get("users", { type: "json" }),
    env.LOE_KV.get("schedules", { type: "json" }),
  ]);

  const lastState = lastStateRaw && typeof lastStateRaw === "object" ? lastStateRaw : {};
  const users = usersRaw && typeof usersRaw === "object" ? usersRaw : {};
  const schedules = schedulesRaw && typeof schedulesRaw === "object" ? schedulesRaw : {};

  if (Object.keys(users).length === 0) return;

  const kyiv = getKyivNowParts(nowObj);

  const groupIntervalsToday = {};
  for (const [group, daysMap] of Object.entries(lastState)) {
    if (daysMap && typeof daysMap === "object" && Array.isArray(daysMap[kyiv.dateStr])) {
      groupIntervalsToday[group] = daysMap[kyiv.dateStr];
    }
  }

  for (const [group, schedText] of Object.entries(schedules)) {
    if (!groupIntervalsToday[group] && typeof schedText === "string" && schedText.includes(kyiv.dateStr)) {
      groupIntervalsToday[group] = extractIntervalsFromHtmlText(schedText);
    }
  }

  const dueAlertsByGroup = {};

  for (const [group, intervals] of Object.entries(groupIntervalsToday)) {
    for (const rawInterval of intervals) {
      const parsed = parseIntervalMinutes(rawInterval);
      if (!parsed) continue;

      const { startMin, endMin, startStr, endStr } = parsed;

      if (startMin - kyiv.kyivMinutesOfDay === 15) {
        if (!dueAlertsByGroup[group]) dueAlertsByGroup[group] = [];
        dueAlertsByGroup[group].push({
          type: "off",
          startStr,
          endStr,
          eventKey: `off:${kyiv.dateStr}_${group}_${startStr}`,
        });
      }

      if (endMin - kyiv.kyivMinutesOfDay === 15) {
        if (!dueAlertsByGroup[group]) dueAlertsByGroup[group] = [];
        dueAlertsByGroup[group].push({
          type: "on",
          startStr,
          endStr,
          eventKey: `on:${kyiv.dateStr}_${group}_${endStr}`,
        });
      }
    }
  }

  if (Object.keys(dueAlertsByGroup).length === 0) return;

  for (const [chatId, userInfo] of Object.entries(users)) {
    const subscribedGroups = Array.isArray(userInfo?.groups) ? userInfo.groups : [];
    const messagesToSend = [];

    for (const group of subscribedGroups) {
      const alerts = dueAlertsByGroup[group];
      if (!alerts) continue;

      for (const alert of alerts) {
        const dedupKey = `rem_15m:${chatId}:${alert.eventKey}`;
        const alreadySent = await env.LOE_KV.get(dedupKey);
        if (alreadySent) continue;

        if (alert.type === "off") {
          messagesToSend.push({
            dedupKey,
            text:
              `⏳ <b>Увага! Через 15 хвилин відключення світла</b>\n` +
              `• <b>Група:</b> <code>${group}</code>\n` +
              `• <b>Початок о:</b> <code>${alert.startStr}</code>\n` +
              `• <b>Інтервал:</b> <code>${alert.startStr} – ${alert.endStr}</code>`,
          });
        } else if (alert.type === "on") {
          messagesToSend.push({
            dedupKey,
            text:
              `💡 <b>Через 15 хвилин має з'явитися світло</b>\n` +
              `• <b>Група:</b> <code>${group}</code>\n` +
              `• <b>Орієнтовне увімкнення о:</b> <code>${alert.endStr}</code>\n` +
              `• <b>Інтервал відключення:</b> <code>${alert.startStr} – ${alert.endStr}</code>`,
          });
        }
      }
    }

    for (const item of messagesToSend) {
      // Чисте повідомлення без кнопок
      const ok = await sendTelegramMessage(env, chatId, item.text);
      if (ok) {
        await env.LOE_KV.put(item.dedupKey, "1", { expirationTtl: 172800 });
      }
    }
  }
}

function isAuthorizedSync(request, env) {
  if (!env.SYNC_SECRET) return false;
  const authHeader = request.headers.get("Authorization") || "";
  const token = authHeader.startsWith("Bearer ") ? authHeader.slice(7).trim() : "";
  return token === env.SYNC_SECRET;
}

async function handleSync(request, env) {
  if (!isAuthorizedSync(request, env)) {
    return new Response(JSON.stringify({ error: "Unauthorized" }), {
      status: 401,
      headers: { "Content-Type": "application/json" },
    });
  }

  if (request.method === "GET") {
    const [pageHash, users, lastState, schedules] = await Promise.all([
      env.LOE_KV.get("page_hash"),
      env.LOE_KV.get("users", { type: "json" }),
      env.LOE_KV.get("last_state", { type: "json" }),
      env.LOE_KV.get("schedules", { type: "json" }),
    ]);

    return new Response(
      JSON.stringify({
        page_hash: pageHash || "",
        users: users && typeof users === "object" ? users : {},
        last_state: lastState && typeof lastState === "object" ? lastState : {},
        schedules: schedules && typeof schedules === "object" ? schedules : {},
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  }

  if (request.method === "POST") {
    const body = await request.json();
    const writes = [];

    if (typeof body.page_hash === "string") {
      writes.push(env.LOE_KV.put("page_hash", body.page_hash));
    }
    if (body.schedules && typeof body.schedules === "object") {
      writes.push(env.LOE_KV.put("schedules", JSON.stringify(body.schedules)));
    }
    if (body.last_state && typeof body.last_state === "object") {
      writes.push(env.LOE_KV.put("last_state", JSON.stringify(body.last_state)));
    }

    await Promise.all(writes);
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }

  return new Response("Method Not Allowed", { status: 405 });
}

async function handleTelegramUpdate(request, env) {
  const update = await request.json();

  const usersRaw = await env.LOE_KV.get("users", { type: "json" });
  const users = usersRaw && typeof usersRaw === "object" ? usersRaw : {};
  const schedulesRaw = await env.LOE_KV.get("schedules", { type: "json" });
  const schedules = schedulesRaw && typeof schedulesRaw === "object" ? schedulesRaw : {};

  if (update?.callback_query) {
    const cb = update.callback_query;
    const chatId = String(cb.message?.chat?.id || cb.from?.id || "");
    const messageId = cb.message?.message_id;
    const data = String(cb.data || "");
    if (!chatId) return new Response("OK", { status: 200 });

    const currentUser =
      users[chatId] && typeof users[chatId] === "object"
        ? users[chatId]
        : { groups: [] };
    const groupsSet = new Set(Array.isArray(currentUser.groups) ? currentUser.groups : []);

    if (data.startsWith("toggle_group:")) {
      const chosenGroup = data.replace("toggle_group:", "");
      if (!ALL_GROUPS.includes(chosenGroup)) {
        await answerCallbackQuery(env, cb.id, "Невідома група");
        return new Response("OK", { status: 200 });
      }

      let statusText = "";
      if (groupsSet.has(chosenGroup)) {
        groupsSet.delete(chosenGroup);
        statusText = `Групу ${chosenGroup} прибрано`;
      } else {
        groupsSet.add(chosenGroup);
        statusText = `Групу ${chosenGroup} додано`;
      }

      const updatedGroups = Array.from(groupsSet);
      users[chatId] = { ...currentUser, groups: updatedGroups };
      await env.LOE_KV.put("users", JSON.stringify(users));
      await answerCallbackQuery(env, cb.id, statusText);

      const menuText =
        `✅ <b>${statusText}</b>.\n` +
        `Активні групи: <code>${updatedGroups.join(", ") || "немає"}</code>\n` +
        `Натисніть <b>«💡 Мій графік»</b>, щоб переглянути розклад без зайвих кнопок.`;

      if (messageId) {
        await editTelegramMessage(env, chatId, messageId, menuText, buildGroupsKeyboard(updatedGroups));
      } else {
        await sendTelegramMessage(env, chatId, menuText, buildGroupsKeyboard(updatedGroups));
      }
      return new Response("OK", { status: 200 });
    }

    if (data === "my_schedule") {
      const subscribed = Array.isArray(currentUser.groups) ? currentUser.groups : [];
      await answerCallbackQuery(env, cb.id);

      if (subscribed.length === 0) {
        await sendTelegramMessage(
          env,
          chatId,
          "У вас ще не обрано жодної черги. Натисніть кнопку з номером групи нижче:",
          buildGroupsKeyboard([])
        );
      } else {
        const blocks = subscribed.map(
          (g) => schedules[g] || `💡 <b>Група ${g}:</b> даних поки немає.`
        );
        // Графік виводимо без кнопок, щоб не засмічувати чат
        await sendTelegramMessage(env, chatId, blocks.join("\n\n━━━━━━━━━━━━━━\n\n"));
      }
      return new Response("OK", { status: 200 });
    }

    if (data === "all_groups_info") {
      await answerCallbackQuery(env, cb.id);
      const subscribed = Array.isArray(currentUser.groups) ? currentUser.groups : [];
      const infoText =
        `Оберіть чергу нижче (активні позначені ✅), а потім натисніть <b>«💡 Мій графік»</b>.`;

      if (messageId) {
        await editTelegramMessage(env, chatId, messageId, infoText, buildGroupsKeyboard(subscribed));
      } else {
        await sendTelegramMessage(env, chatId, infoText, buildGroupsKeyboard(subscribed));
      }
      return new Response("OK", { status: 200 });
    }

    await answerCallbackQuery(env, cb.id);
    return new Response("OK", { status: 200 });
  }

  const msg = update?.message;
  if (!msg || !msg.chat || !msg.text) {
    return new Response("OK", { status: 200 });
  }

  const chatId = String(msg.chat.id);
  const text = msg.text.trim();
  const currentUser =
    users[chatId] && typeof users[chatId] === "object"
      ? users[chatId]
      : { groups: [] };

  const groupMatch = text.match(/^(?:\/group\s+)?([1-6]\.[12])$/);
  if (groupMatch) {
    const chosenGroup = groupMatch[1];
    const groupsSet = new Set(Array.isArray(currentUser.groups) ? currentUser.groups : []);
    if (groupsSet.has(chosenGroup)) {
      groupsSet.delete(chosenGroup);
    } else {
      groupsSet.add(chosenGroup);
    }
    const updatedGroups = Array.from(groupsSet);
    users[chatId] = { ...currentUser, groups: updatedGroups };
    await env.LOE_KV.put("users", JSON.stringify(users));

    const scheduleInfo = schedules[chosenGroup] || "Графік для цієї групи ще не завантажено.";
    // Оновлення групи — без дублювання великої клавіатури
    await sendTelegramMessage(
      env,
      chatId,
      `✅ Оновлено підписки для групи <code>${chosenGroup}</code>.\n` +
        `Активні групи: <code>${updatedGroups.join(", ") || "немає"}</code>\n\n` +
        scheduleInfo
    );
    return new Response("OK", { status: 200 });
  }

  if (text === "/groups") {
    const subscribed = Array.isArray(currentUser.groups) ? currentUser.groups : [];
    await sendTelegramMessage(
      env,
      chatId,
      `Оберіть чергу кнопкою нижче (активні позначені ✅):`,
      buildGroupsKeyboard(subscribed)
    );
    return new Response("OK", { status: 200 });
  }

  if (text === "/schedule" || text === "/status") {
    const subscribed = Array.isArray(currentUser.groups) ? currentUser.groups : [];
    if (subscribed.length === 0) {
      await sendTelegramMessage(
        env,
        chatId,
        `У вас ще не обрано чергу. Надішліть номер (наприклад, <code>3.1</code>) або команду <code>/groups</code>.`,
        buildGroupsKeyboard([])
      );
    } else {
      const blocks = subscribed.map(
        (g) => schedules[g] || `💡 <b>Група ${g}:</b> даних поки немає.`
      );
      // Графік — без кнопок
      await sendTelegramMessage(env, chatId, blocks.join("\n\n━━━━━━━━━━━━━━\n\n"));
    }
    return new Response("OK", { status: 200 });
  }

  if (text === "/start") {
    const subscribed = Array.isArray(currentUser.groups) ? currentUser.groups : [];
    await sendTelegramMessage(
      env,
      chatId,
      `👋 Привіт! Оберіть чергу кнопкою нижче або надішліть номер (наприклад, <code>3.1</code>). Для перегляду графіка без зайвих кнопок використовуйте <code>/schedule</code> або кнопку <b>«💡 Мій графік»</b>.`,
      buildGroupsKeyboard(subscribed)
    );
    return new Response("OK", { status: 200 });
  }

  await sendTelegramMessage(
    env,
    chatId,
    `Надішліть номер черги (наприклад, <code>3.1</code>), <code>/schedule</code> для графіка або <code>/groups</code> для меню вибору черг.`
  );
  return new Response("OK", { status: 200 });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/sync") {
      return handleSync(request, env);
    }

    if (request.method === "POST") {
      return handleTelegramUpdate(request, env);
    }

    return new Response("LOE bot worker is running", { status: 200 });
  },

  async scheduled(event, env, ctx) {
    const now = new Date(event.scheduledTime || Date.now());
    const kyiv = getKyivNowParts(now);

    ctx.waitUntil(check15MinOutageReminders(env, now));

    if (kyiv.minute % 2 === 0) {
      ctx.waitUntil(triggerGitHubWorkflow(env));
    }
  },
};
