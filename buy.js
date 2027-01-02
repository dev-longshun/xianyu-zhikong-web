// 在线购买（2026-12-08）：下单、付款、取码都调激活码登记处的 /api/v1/shop/*（软件本体 cloud/license-server/shop.py）。
// 价格、能用的付款方式以接口为准；登记处没开放或连不上时，改成引导进 QQ 群购买。
// 订单号 + 查单令牌存在本机浏览器（localStorage），关掉页面再回来还能看到；换了设备凭订单号 + 联系方式找回。
(function () {
  'use strict';

  var LOCAL = /^(localhost|127\.0\.0\.1)$/.test(location.hostname);
  var params = new URLSearchParams(location.search);
  // 主域名直连；被墙时换经 Cloudflare 的备用域名。本机预览可以用 ?api= 指到本机登记处（线上一律不认，免得被人拿链接指到假接口）
  var API_BASES = LOCAL && params.get('api')
    ? [params.get('api').replace(/\/$/, '')]
    : ['https://license.longjinapi.com', 'https://license2.longjinapi.com'];
  var STORE_KEY = 'xzk_buy_last_order';
  var MOBILE = /Android|iPhone|iPad|iPod|Mobile|HarmonyOS/i.test(navigator.userAgent);
  var IN_WECHAT = /MicroMessenger/i.test(navigator.userAgent);
  var DESKTOP_QUERY = '(min-width: 768px) and (hover: hover) and (pointer: fine)';
  var ALIPAY_FRAME_SIZE = 200;
  var CHANNEL_NAMES = { alipay: '支付宝', wechat: '微信支付' };
  var TIER_NAMES = { basic: '基础版', pro: '高级版' };

  function isDesktop() {
    return !MOBILE && !!(window.matchMedia && window.matchMedia(DESKTOP_QUERY).matches);
  }

  function safeWebUrl(value) {
    if (!value) return '';
    try {
      var url = new URL(value);
      var okProto = url.protocol === 'https:' || (LOCAL && url.protocol === 'http:');
      if (!okProto || url.username || url.password) return '';
      return url.toString();
    } catch (e) {
      return '';
    }
  }

  function resolveAlipayGoUrl(pay) {
    if (!pay) return '';
    if (typeof pay.goPath === 'string' && pay.goPath.indexOf('/api/v1/shop/alipay/go/') === 0) {
      return safeWebUrl(API_BASES[state.apiIndex] + pay.goPath);
    }
    return safeWebUrl(pay.payUrl || pay.codeUrl || '');
  }

  function toAlipayFrameUrl(goUrl) {
    try {
      var url = new URL(goUrl);
      url.searchParams.set('pc', '1');
      return url.toString();
    } catch (e) {
      return '';
    }
  }

  var $ = function (id) { return document.getElementById(id); };
  var app = $('buy-app');
  if (!app) return;
  var form = $('buy-form');
  var state = { plans: [], channels: [], renew: null, order: null, token: '', contact: '', timer: 0, apiIndex: 0, clockOffset: 0 };
  // 人机验证（登记处 2.1.0）：价目表接口给了站点密钥才启用；令牌一次性，每次下单后不管成败都换新的。
  // 2.2.0 起服务商可以是自托管 Cap（captchaProvider = 'cap'）：组件和 WASM 都从本站 /cap/ 取，nginx 转到 capd
  var captcha = { siteKey: '', widget: null, token: '', failed: false, provider: '' };
  var CAPTCHA_SRC = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
  var CAPTCHA_FAILED = '人机验证加载不出来，刷新一下页面，或进 QQ 群私聊群主购买。';

  function setupCap(siteKey) {
    var assets = location.origin + '/cap/assets/';
    window.CAP_CUSTOM_WASM_URL = assets + 'cap_wasm_bg.wasm';
    window.CAP_CUSTOM_HASHWX_URL = assets + 'hashwx.wasm';
    window.CAP_PAKO_URL = assets + 'pako_inflate.min.js';
    var render = function () {
      $('buy-captcha-msg').textContent = '';
      var holder = $('buy-captcha-widget');
      holder.textContent = '';
      var widget = document.createElement('cap-widget');
      widget.setAttribute('data-cap-api-endpoint', location.origin + '/cap/' + siteKey + '/');
      widget.addEventListener('solve', function (e) { captcha.token = e.detail.token; showError(''); });
      widget.addEventListener('reset', function () { captcha.token = ''; });
      widget.addEventListener('error', function () { captcha.token = ''; });
      holder.appendChild(widget);
      captcha.widget = widget;
    };
    captcha.render = render;
    var script = document.createElement('script');
    script.src = assets + 'widget.js';
    script.async = true;
    script.onload = render;
    script.onerror = function () { captcha.failed = true; $('buy-captcha-msg').textContent = CAPTCHA_FAILED; };
    document.head.appendChild(script);
  }

  function setupCaptcha(siteKey, provider) {
    captcha.siteKey = siteKey;
    captcha.provider = provider || '';
    if (captcha.provider === 'cap') { $('buy-captcha').hidden = false; return setupCap(siteKey); }
    var box = $('buy-captcha');
    box.hidden = false;
    var giveUp = window.setTimeout(function () {
      if (captcha.widget === null) { captcha.failed = true; $('buy-captcha-msg').textContent = CAPTCHA_FAILED; }
    }, 8000);
    var render = function () {
      if (!window.turnstile || captcha.widget !== null) return;
      window.clearTimeout(giveUp);
      captcha.failed = false;
      $('buy-captcha-msg').textContent = '';
      captcha.widget = window.turnstile.render($('buy-captcha-widget'), {
        sitekey: siteKey, action: 'buy-order', theme: 'light', language: 'zh-cn', size: 'flexible',
        callback: function (token) { captcha.token = token; showError(''); },
        'expired-callback': function () { captcha.token = ''; },
        'error-callback': function () { captcha.token = ''; }
      });
    };
    var script = document.createElement('script');
    script.src = CAPTCHA_SRC;
    script.async = true;
    script.onload = render;
    script.onerror = function () { window.clearTimeout(giveUp); captcha.failed = true; $('buy-captcha-msg').textContent = CAPTCHA_FAILED; };
    document.head.appendChild(script);
  }

  function resetCaptcha() {
    captcha.token = '';
    // Cap：换一个新组件（令牌一次性）
    if (captcha.provider === 'cap') { if (captcha.render) captcha.render(); return; }
    if (captcha.widget !== null && window.turnstile) window.turnstile.reset(captcha.widget);
  }

  // ------------------------------------------------------------------ 接口

  function request(path, body) {
    var init = body === undefined ? { method: 'GET' } : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
    };
    var tryBase = function (index) {
      return fetch(API_BASES[index] + path, init).then(function (res) {
        state.apiIndex = index;
        return res.json().catch(function () { return {}; }).then(function (data) {
          if (!res.ok) {
            var error = new Error(data.message || (res.status === 429 ? '操作太频繁，请稍后再试' : '请求失败（' + res.status + '）'));
            error.code = data.error || '';
            error.status = res.status;
            throw error;
          }
          return data;
        });
      }, function (networkError) {
        if (index + 1 < API_BASES.length) return tryBase(index + 1);
        var error = new Error('连不上服务器，检查网络后再试');
        error.code = 'network';
        throw error;
      });
    };
    return tryBase(state.apiIndex);
  }

  function saveLast(order, token, contact) {
    try {
      localStorage.setItem(STORE_KEY, JSON.stringify({ orderNo: order, token: token || '', contact: contact || '', at: Date.now() }));
    } catch (e) { /* 存不了就算了 */ }
  }

  function readLast() {
    try { return JSON.parse(localStorage.getItem(STORE_KEY) || 'null'); } catch (e) { return null; }
  }

  // ------------------------------------------------------------------ 下单表单

  function selected(name) {
    var input = form.querySelector('input[name="' + name + '"]:checked');
    return input ? input.value : '';
  }

  function yuanText(price) { return String(price).replace(/\.00$/, ''); }

  function renderPlans() {
    var box = $('buy-plans');
    var known = {};
    state.plans.forEach(function (plan) { known[plan.id] = plan; });
    // 测试商品（站长在后台打开时才有）：追加一个格子
    state.plans.forEach(function (plan) {
      if (box.querySelector('[data-plan="' + plan.id + '"]')) return;
      var label = document.createElement('label');
      label.className = 'buy-plan buy-plan-test';
      label.setAttribute('data-plan', plan.id);
      label.setAttribute('data-tier', plan.tier);
      label.innerHTML = '<input type="radio" name="plan"><span class="buy-plan-top"><span class="buy-plan-name">测试</span><span class="buy-plan-period"></span></span>'
        + '<span class="buy-plan-price"><b></b> 元</span><span class="buy-plan-fit">站长测试付款用，测完在后台隐藏</span>';
      label.querySelector('input').value = plan.id;
      label.querySelector('.buy-plan-period').textContent = plan.name.replace(/^测试\s*·\s*/, '');
      box.appendChild(label);
    });
    Array.prototype.forEach.call(box.querySelectorAll('.buy-plan'), function (tile) {
      var plan = known[tile.getAttribute('data-plan')];
      tile.hidden = !plan;
      if (plan) tile.querySelector('.buy-plan-price b').textContent = yuanText(plan.price);
    });
  }

  function renderChannels() {
    var box = $('buy-channels');
    box.textContent = '';
    state.channels.forEach(function (channel, index) {
      var label = document.createElement('label');
      label.className = 'buy-channel buy-channel-' + channel.id;
      var input = document.createElement('input');
      input.type = 'radio';
      input.name = 'channel';
      input.value = channel.id;
      // 微信里打开默认选微信；其余默认第一个（支付宝）
      input.checked = IN_WECHAT ? channel.id === 'wechat' : index === 0;
      label.appendChild(input);
      label.appendChild(document.createTextNode(' ' + channel.name));
      box.appendChild(label);
    });
    if (!form.querySelector('input[name="channel"]:checked') && box.querySelector('input')) box.querySelector('input').checked = true;
  }

  function planById(id) {
    for (var i = 0; i < state.plans.length; i++) if (state.plans[i].id === id) return state.plans[i];
    return null;
  }

  function refreshForm() {
    var renew = selected('kind') === 'renew';
    $('buy-renew').hidden = !renew;
    // 续费只能选同一个版本：认出了码就把另一个版本的格子灰掉
    var tier = renew && state.renew ? state.renew.tier : '';
    Array.prototype.forEach.call($('buy-plans').querySelectorAll('.buy-plan'), function (tile) {
      var input = tile.querySelector('input');
      var off = !!tier && tile.getAttribute('data-tier') !== tier;
      input.disabled = off;
      tile.classList.toggle('is-off', off);
      if (off && input.checked) input.checked = false;
      tile.classList.toggle('is-on', input.checked);
    });
    var plan = planById(selected('plan'));
    $('buy-total').textContent = plan ? yuanText(plan.price) : '0';
    $('buy-order-item').textContent = plan
      ? plan.name + (renew ? (state.renew ? '，续费 ' + state.renew.code : '，续费') : '')
      : '先在左边选一个版本和时长';
    var channel = selected('channel');
    var short = { alipay: '支付宝', wechat: '微信' };
    $('buy-submit').textContent = plan && channel ? '用' + short[channel] + '付 ' + yuanText(plan.price) + ' 元' : '去付款';
  }

  function showError(message) { $('buy-error').textContent = message || ''; }

  function checkRenew() {
    var code = $('buy-renew-code').value.trim();
    var info = $('buy-renew-info');
    state.renew = null;
    if (!code) {
      info.textContent = '先填原来的激活码。';
      refreshForm();
      return Promise.resolve(false);
    }
    info.textContent = '查询中…';
    return request('/api/v1/shop/renew-check', { code: code }).then(function (data) {
      state.renew = data;
      var expiry = data.activated && data.expiresAt
        ? (data.expiresAt * 1000 > Date.now() + state.clockOffset ? '，' + fmtDate(data.expiresAt) + ' 到期' : '，已于 ' + fmtDate(data.expiresAt) + ' 到期')
        : (data.activated ? '' : '，还没激活');
      info.textContent = data.code + ' 是' + data.tierName + expiry + '。续费时长加在这个码上。';
      refreshForm();
      return true;
    }, function (error) {
      info.textContent = error.message;
      refreshForm();
      return false;
    });
  }

  function submitOrder(event) {
    event.preventDefault();
    showError('');
    var plan = selected('plan');
    var channel = selected('channel');
    if (!plan) return showError('先选一个版本和时长。');
    if (!channel) return showError('先选付款方式。');
    var renew = selected('kind') === 'renew';
    var ready = renew && !state.renew ? checkRenew() : Promise.resolve(true);
    ready.then(function (ok) {
      if (!ok) return showError('续费要先填对原来的激活码。');
      if (captcha.siteKey && !captcha.token) return showError(captcha.failed ? CAPTCHA_FAILED : '先完成上面的人机验证，再去付款。');
      var button = $('buy-submit');
      button.disabled = true;
      var contact = $('buy-contact').value.trim();
      return request('/api/v1/shop/orders', {
        plan: plan, channel: channel, contact: contact, renewCode: renew ? $('buy-renew-code').value.trim() : '', mobile: MOBILE,
        turnstileToken: captcha.token
      }).then(function (data) {
        resetCaptcha();
        state.token = data.token;
        state.contact = contact;
        saveLast(data.orderNo, data.token, contact);
        history.replaceState(null, '', '/buy/?order=' + encodeURIComponent(data.orderNo) + '&t=' + encodeURIComponent(data.token));
        // 手机上用支付宝（非微信内）：直接跳本站跳转入口进入支付宝收银台，付完跳回本页
        var goUrl = data.channel === 'alipay' ? resolveAlipayGoUrl(data.pay) : '';
        if (MOBILE && !IN_WECHAT && goUrl) {
          location.href = goUrl;
          return;
        }
        showOrder(data);
      }, function (error) {
        resetCaptcha();
        showError(error.code === 'closed' ? '在线购买暂未开放，请进 QQ 群私聊群主购买。' : error.message);
      }).then(function () { button.disabled = false; });
    });
  }

  // ------------------------------------------------------------------ 付款与结果

  function fmtDate(ts) {
    var d = new Date(ts * 1000);
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }

  function fmtDuration(seconds) {
    if (seconds % (365 * 86400) === 0) return (seconds / (365 * 86400)) + ' 年';
    if (seconds % (30 * 86400) === 0) return (seconds / (30 * 86400)) + ' 个月';
    return Math.round(seconds / 86400) + ' 天';
  }

  function show(section) {
    form.hidden = section !== 'form';
    $('buy-pay').hidden = section !== 'pay';
    $('buy-result').hidden = section !== 'result';
    $('buy-closed').hidden = true;
    if (section !== 'pay') $('buy-qr').textContent = '';
    if (section !== 'form') app.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }

  function drawQr(text, label) {
    var box = $('buy-qr');
    box.textContent = '';
    if (typeof qrcode !== 'function') {
      box.textContent = '二维码加载失败，刷新页面再试';
      return;
    }
    var qr = qrcode(0, 'M');
    qr.addData(text);
    qr.make();
    var count = qr.getModuleCount();
    var scale = 6;
    var margin = 4;
    var size = (count + margin * 2) * scale;
    var canvas = document.createElement('canvas');
    canvas.width = size;
    canvas.height = size;
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', label || '微信付款二维码');
    var ctx = canvas.getContext('2d');
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, size, size);
    ctx.fillStyle = '#000000';
    for (var r = 0; r < count; r++) {
      for (var c = 0; c < count; c++) {
        if (qr.isDark(r, c)) ctx.fillRect((c + margin) * scale, (r + margin) * scale, scale, scale);
      }
    }
    box.appendChild(canvas);
  }

  function showOrder(order) {
    state.order = order;
    state.clockOffset = order.serverTime ? order.serverTime * 1000 - Date.now() : 0;
    if (order.status === 'paid' || order.status === 'refunded') return showResult(order);
    if (order.status !== 'pending') return showEnded(order);
    show('pay');
    var channel = CHANNEL_NAMES[order.channel] || order.channel;
    $('buy-pay-title').textContent = '用' + channel + '扫码付款';
    $('buy-pay-meta').textContent = order.plan.name + (order.kind === 'renew' ? '（续费）' : '') + ' · ' + yuanText(order.amount) + ' 元 · 订单号 ' + order.orderNo;
    var open = $('buy-pay-open');
    open.hidden = true;
    var pay = order.pay || {};
    if (order.channel === 'alipay') {
      var box = $('buy-qr');
      box.textContent = '';
      var goUrl = resolveAlipayGoUrl(pay);
      var desktopFrame = isDesktop() && goUrl ? toAlipayFrameUrl(goUrl) : '';
      if (desktopFrame) {
        // 电脑端嵌入支付宝官方订单码：避免扫码时弹「您即将离开支付宝」，并定死浅色防深色黑边
        var wrap = document.createElement('div');
        wrap.className = 'buy-qr-frame';
        var iframe = document.createElement('iframe');
        iframe.src = desktopFrame;
        iframe.title = '支付宝付款二维码';
        iframe.width = String(ALIPAY_FRAME_SIZE);
        iframe.height = String(ALIPAY_FRAME_SIZE);
        iframe.setAttribute('scrolling', 'no');
        iframe.setAttribute('referrerpolicy', 'no-referrer');
        iframe.style.width = ALIPAY_FRAME_SIZE + 'px';
        iframe.style.height = ALIPAY_FRAME_SIZE + 'px';
        iframe.style.colorScheme = 'light';
        iframe.style.background = '#fff';
        iframe.style.overflow = 'hidden';
        wrap.appendChild(iframe);
        box.appendChild(wrap);
        $('buy-pay-hint').textContent = '打开手机支付宝扫一扫。';
      } else if (goUrl) {
        drawQr(goUrl, '支付宝付款二维码');
        open.href = goUrl;
        open.hidden = false;
        $('buy-pay-hint').textContent = IN_WECHAT
          ? '微信内无法直接打开支付宝，请点右上角选「在浏览器打开」，或用另一台手机的支付宝扫码，也可以换微信付款。'
          : MOBILE ? '在手机上可以直接点「打开支付宝付款」。' : '打开手机支付宝扫一扫。';
      } else {
        $('buy-pay-hint').textContent = '没能拿到付款地址，请换一种付款方式重新下单。';
      }
    } else {
      if (pay.codeUrl) drawQr(pay.codeUrl, '微信付款二维码');
      $('buy-pay-hint').textContent = IN_WECHAT ? '长按二维码，选「识别图中二维码」付款。'
        : MOBILE ? '用另一台手机的微信扫码；或者截图后在微信里识别，也可以换支付宝付款。' : '打开手机微信扫一扫。';
    }
    startPolling();
  }

  function showEnded(order) {
    stopPolling();
    show('pay');
    $('buy-qr').textContent = '';
    $('buy-pay-open').hidden = true;
    $('buy-pay-title').textContent = order.status === 'closed' ? '订单已关闭' : '没能拉起付款';
    $('buy-pay-meta').textContent = '订单号 ' + order.orderNo;
    $('buy-pay-hint').textContent = order.status === 'closed'
      ? '超过时间没付款，二维码已失效。如果其实已经付了钱，稍等几分钟刷新本页，系统会自动补发；还没有的话带上订单号进 QQ 群找群主。'
      : '请换一种付款方式重新下单。';
    $('buy-pay-status').textContent = '';
  }

  function showResult(order) {
    stopPolling();
    show('result');
    var result = order.result || {};
    var refunded = order.status === 'refunded';
    $('buy-result-title').textContent = refunded ? '这笔订单已退款' : order.kind === 'renew' && result.renewed ? '续费成功' : '付款成功';
    $('buy-code').textContent = result.code || '';
    $('buy-copy').hidden = !!result.renewed || refunded;
    $('buy-result-steps').hidden = !!result.renewed || refunded;
    if (refunded) {
      $('buy-result-lede').textContent = '钱已原路退回' + (result.revoked ? '，这个激活码已作废。' : '。');
    } else if (result.renewed) {
      $('buy-result-lede').textContent = '已给下面这个激活码加了 ' + fmtDuration(order.durationSeconds) + '。在客户端「设置 › 关于与更新」的授权信息里点「重新检查」立即生效，不点也会在 10 分钟内生效。';
    } else {
      $('buy-result-lede').textContent = '这是你的激活码（' + (TIER_NAMES[order.tier] || '') + ' · ' + fmtDuration(order.durationSeconds) + '，从第一次激活开始计时）。请复制保存好。';
    }
    $('buy-result-meta').textContent = '订单号 ' + order.orderNo + ' · ' + yuanText(order.amount) + ' 元 · ' + (CHANNEL_NAMES[order.channel] || '');
  }

  function poll() {
    if (!state.order) return;
    var lookup = !state.token;
    var call = lookup
      ? request('/api/v1/shop/lookup', { orderNo: state.order.orderNo, contact: state.contact })
      : request('/api/v1/shop/orders/' + encodeURIComponent(state.order.orderNo) + '?t=' + encodeURIComponent(state.token));
    call.then(function (data) {
      if (data.status === 'pending') {
        var left = Math.round((data.payExpiresAt * 1000 - (Date.now() + state.clockOffset)) / 1000);
        $('buy-pay-status').textContent = left > 0
          ? '等待付款… 二维码 ' + Math.floor(left / 60) + ' 分 ' + String(left % 60).padStart(2, '0') + ' 秒内有效，付完这里会自动显示激活码'
          : '二维码已过期。如果已经付了钱，稍等片刻这里会自动更新；没付的请重新下单。';
        // 过期 10 分钟后不再轮询（服务器那边对账会关单）
        if (left < -600) stopPolling();
        return;
      }
      showOrder(data);
    }, function (error) {
      $('buy-pay-status').textContent = error.code === 'network' ? '网络不太好，正在重试…' : error.message;
    });
  }

  function startPolling() {
    stopPolling();
    poll();
    state.timer = window.setInterval(poll, 2000);
  }

  function stopPolling() {
    if (state.timer) window.clearInterval(state.timer);
    state.timer = 0;
  }

  function loadOrder(orderNo, token) {
    state.token = token;
    return request('/api/v1/shop/orders/' + encodeURIComponent(orderNo) + '?t=' + encodeURIComponent(token)).then(function (data) {
      state.contact = '';
      showOrder(data);
      return true;
    }, function (error) {
      showError(error.message);
      return false;
    });
  }

  // ------------------------------------------------------------------ 启动

  function closed(text) {
    form.hidden = true;
    $('buy-closed').hidden = false;
    if (text) $('buy-closed-text').textContent = text;
  }

  function init() {
    form.addEventListener('change', function (event) {
      if (event.target.name === 'kind') {
        state.renew = null;
        $('buy-renew-info').textContent = '续费只能选同一个版本，时长加在原来的码上，不用换码。';
      }
      refreshForm();
    });
    form.addEventListener('submit', submitOrder);
    $('buy-renew-check').addEventListener('click', checkRenew);
    $('buy-renew-code').addEventListener('input', function () { state.renew = null; refreshForm(); });
    $('buy-renew-code').addEventListener('keydown', function (event) {
      if (event.key === 'Enter') { event.preventDefault(); checkRenew(); }
    });
    $('buy-pay-back').addEventListener('click', function () {
      stopPolling();
      history.replaceState(null, '', '/buy/');
      show('form');
    });
    $('buy-again').addEventListener('click', function () {
      history.replaceState(null, '', '/buy/');
      $('buy-renew-code').value = '';
      state.renew = null;
      show('form');
      refreshForm();
    });
    $('buy-copy').addEventListener('click', function () {
      var text = $('buy-code').textContent;
      var done = function () { $('buy-copy').textContent = '已复制'; window.setTimeout(function () { $('buy-copy').textContent = '复制激活码'; }, 2000); };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () { selectCode(); });
      } else {
        selectCode();
      }
    });
    $('buy-lookup-form').addEventListener('submit', function (event) {
      event.preventDefault();
      showError('');
      var orderNo = $('buy-lookup-no').value.trim().toUpperCase();
      var contact = $('buy-lookup-contact').value.trim();
      if (!orderNo || !contact) return showError('订单号和联系方式都要填。');
      request('/api/v1/shop/lookup', { orderNo: orderNo, contact: contact }).then(function (data) {
        state.token = '';
        state.contact = contact;
        $('buy-lookup').open = false;
        showOrder(data);
      }, function (error) { showError(error.message); });
    });

    var wanted = params.get('plan');
    var orderNo = params.get('order');
    var token = params.get('t');

    request('/api/v1/shop/plans').then(function (data) {
      state.plans = data.plans || [];
      state.channels = data.channels || [];
      renderPlans();
      renderChannels();
      if (wanted && planById(wanted)) {
        var input = form.querySelector('input[name="plan"][value="' + wanted + '"]');
        if (input) input.checked = true;
      }
      refreshForm();
      if (orderNo && token) return loadOrder(orderNo, token);
      var last = readLast();
      // 支付宝手机端付完跳回只带 ?order=，不带令牌：本机有同一单就自动补上令牌查结果，否则展开找回框
      if (orderNo && !token) {
        if (last && last.orderNo === orderNo && last.token) return loadOrder(orderNo, last.token);
        $('buy-lookup-no').value = orderNo;
        $('buy-lookup').open = true;
      }
      if (!data.open) return closed('在线购买暂未开放。');
      if (!state.channels.length) return closed('在线付款暂时不能用。');
      if (data.turnstileSiteKey) setupCaptcha(data.turnstileSiteKey, data.captchaProvider);
      if (last && last.orderNo && last.token && Date.now() - last.at < 7 * 86400 * 1000) {
        var banner = $('buy-last');
        banner.hidden = false;
        banner.textContent = '';
        var link = document.createElement('a');
        link.className = 'text-link';
        link.href = '/buy/?order=' + encodeURIComponent(last.orderNo) + '&t=' + encodeURIComponent(last.token);
        link.textContent = '查看上次的订单 ' + last.orderNo;
        banner.appendChild(link);
      }
    }, function () {
      closed('连不上购买服务器，稍后刷新再试。');
    });
  }

  function selectCode() {
    var range = document.createRange();
    range.selectNodeContents($('buy-code'));
    var selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    $('buy-copy').textContent = '已选中，按 Ctrl+C 复制';
  }

  init();
})();
