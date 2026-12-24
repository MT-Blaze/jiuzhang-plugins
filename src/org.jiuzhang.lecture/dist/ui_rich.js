/**
 * 讲题台 · 题目富文本渲染（org.jiuzhang.lecture / ui_rich.js）。
 *
 * 只做「数据 → 安全 DOM」：Markdown + LaTeX（MathJax 走宿主本地桥 JzoMath）、
 * 选项、配图、答案与一题多解。题干/解析里的任何尖括号都只走 textContent；
 * 唯一写 innerHTML 的地方是 JzoMath 自己产出的 SVG 字符串（与组卷插件同口径）。
 * 图片只认底座托管路径与 asset:// 逻辑地址，远程/data:/file: 一律不加载。
 */
(function (global) {
  "use strict";

  var mathCache = new Map();

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function safeUri(value) {
    var uri = String(value == null ? "" : value).trim();
    if (!uri || uri.indexOf("\\") >= 0 || /[\s\x00-\x1f]/.test(uri)) return "";
    if (uri.indexOf("..") >= 0) return "";
    if (uri.indexOf("/static/uploads/") === 0) return uri;
    if (uri.indexOf("/static/pending/") === 0) return uri;
    if (uri.indexOf("/static/assets/") === 0) return uri;
    if (uri.indexOf("/static/icons/") === 0) return uri;
    if (uri.indexOf("asset://img_") === 0 && uri.length > 12) return uri;
    return "";
  }

  function imageUri(image) {
    if (!image || typeof image !== "object") return "";
    return safeUri(image.tikz_uri) || safeUri(image.uri) || safeUri(image.path);
  }

  function imageNode(uri, alt) {
    var source = safeUri(uri);
    if (!source) return el("span", "lc-img-missing", "（配图地址不可用）");
    if (source.indexOf("asset://") === 0) {
      return el("span", "lc-img-missing", "（配图 " + source.slice(8) + "）");
    }
    var img = document.createElement("img");
    img.className = "lc-image";
    img.src = source;
    img.alt = alt || "题目配图";
    img.loading = "eager";
    img.decoding = "async";
    img.addEventListener("error", function () {
      if (!img.parentNode) return;
      img.parentNode.replaceChild(el("span", "lc-img-missing", "（配图读取失败）"), img);
    });
    return img;
  }

  function mathNode(tex, display) {
    var span = el("span", display ? "lc-math-block" : "lc-math");
    var source = String(tex == null ? "" : tex).trim();
    var key = (display ? "D:" : "I:") + source;
    var html = mathCache.get(key);
    if (html === undefined) {
      html = global.JzoMath && typeof global.JzoMath.render === "function"
        ? global.JzoMath.render(source, Boolean(display)) : "";
      if (html) mathCache.set(key, html);
    }
    if (html) {
      span.innerHTML = html;
    } else {
      span.textContent = (display ? "$$" : "$") + source + (display ? "$$" : "$");
    }
    return span;
  }

  function blankNode() {
    var span = el("span", "lc-blank");
    span.setAttribute("aria-label", "填空");
    return span;
  }

  /**
   * 行内富文本：图片、行内/独立公式、粗体、填空线。
   * 输入按 Markdown + LaTeX，默认就是纯文本；正则不含后行断言。
   */
  function appendInline(target, value) {
    var text = String(value == null ? "" : value);
    var pattern = /(!\[[^\]]*\]\([^)\s]+\)|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\$\$[\s\S]*?\$\$|\$[^$\n]*?\$|\*\*[^*]+\*\*|\\textbf\{[^{}]*\}|\\textit\{[^{}]*\}|\\paren\*?(?:\[[^\]]*\])?|\\fillin)/g;
    var last = 0;
    var match;
    while ((match = pattern.exec(text)) !== null) {
      if (match.index > last) {
        target.appendChild(document.createTextNode(text.slice(last, match.index)));
      }
      var token = match[0];
      if (token.slice(0, 2) === "![") {
        var parts = token.match(/^!\[([^\]]*)\]\(([^)]+)\)$/);
        if (parts) target.appendChild(imageNode(parts[2], parts[1]));
      } else if (token.slice(0, 2) === "\\[") {
        target.appendChild(mathNode(token.slice(2, -2), true));
      } else if (token.slice(0, 2) === "\\(") {
        target.appendChild(mathNode(token.slice(2, -2), false));
      } else if (token.slice(0, 1) === "$") {
        var doubleDollar = token.slice(0, 2) === "$$";
        target.appendChild(mathNode(doubleDollar ? token.slice(2, -2) : token.slice(1, -1),
          doubleDollar));
      } else if (token.slice(0, 8) === "\\textbf{") {
        var strong = document.createElement("strong");
        appendInline(strong, token.slice(8, -1));
        target.appendChild(strong);
      } else if (token.slice(0, 8) === "\\textit{") {
        var em = document.createElement("em");
        appendInline(em, token.slice(8, -1));
        target.appendChild(em);
      } else if (token.slice(0, 6) === "\\paren") {
        target.appendChild(mathNode(token, false));
      } else if (token === "\\fillin") {
        target.appendChild(blankNode());
      } else {
        var bold = document.createElement("strong");
        bold.textContent = token.slice(2, -2);
        target.appendChild(bold);
      }
      last = pattern.lastIndex;
    }
    if (last < text.length) target.appendChild(document.createTextNode(text.slice(last)));
    return target;
  }

  function appendBody(target, value) {
    target.className = (target.className + " lc-rich").trim();
    return appendInline(target, value);
  }

  function imageStrip(images, altFallback) {
    if (!Array.isArray(images) || !images.length) return null;
    var strip = el("div", "lc-figures");
    images.forEach(function (image) {
      var uri = imageUri(image);
      var alt = image && typeof image.alt === "string" && image.alt ? image.alt : altFallback;
      if (!uri && image && typeof image.id === "string") {
        strip.appendChild(el("span", "lc-img-missing", "（配图 " + image.id + "）"));
        return;
      }
      strip.appendChild(imageNode(uri, alt));
    });
    return strip.children && strip.children.length ? strip : null;
  }

  function referencedInText(text, image) {
    if (!image) return false;
    if (image.uri && text.indexOf(image.uri) >= 0) return true;
    if (image.tikz_uri && text.indexOf(image.tikz_uri) >= 0) return true;
    if (image.id && text.indexOf("asset://" + image.id) >= 0) return true;
    return false;
  }

  function buildStemOptionsView(question) {
    var doc = question && typeof question === "object" ? question : {};
    var article = el("article", "lc-question");
    var stemText = typeof doc.stem === "string" ? doc.stem : "";
    var stem = el("div", "lc-stem");
    appendBody(stem, stemText);
    article.appendChild(stem);

    var images = Array.isArray(doc.images) ? doc.images : [];
    var byId = {};
    images.forEach(function (image) {
      if (image && typeof image.id === "string") byId[image.id] = image;
    });
    var stemImages = images.filter(function (image) {
      return image && image.role === "stem" && !referencedInText(stemText, image);
    });
    var stemStrip = imageStrip(stemImages, "题干配图");
    if (stemStrip) article.appendChild(stemStrip);

    var options = Array.isArray(doc.options) ? doc.options : [];
    if (options.length) {
      var list = el("ol", "lc-options");
      options.forEach(function (option) {
        if (!option || typeof option !== "object") return;
        var row = el("li", "lc-option");
        var key = el("span", "lc-option-key", (option.key || "?") + ".");
        row.appendChild(key);
        var content = el("div", "lc-option-content");
        appendBody(content, option.content || "");
        row.appendChild(content);
        var optionImages = [];
        var seen = {};
        (Array.isArray(option.image_ids) ? option.image_ids : []).forEach(function (imageId) {
          if (byId[imageId] && !seen[imageId]) { seen[imageId] = true; optionImages.push(byId[imageId]); }
        });
        images.forEach(function (image) {
          if (image && image.role === "option" && image.option_key === option.key
              && !seen[image.id]) {
            seen[image.id] = true;
            optionImages.push(image);
          }
        });
        var strip = imageStrip(optionImages, "选项配图");
        if (strip) row.appendChild(strip);
        list.appendChild(row);
      });
      article.appendChild(list);
    }
    return article;
  }

  function buildAnswerView(question) {
    var doc = question && typeof question === "object" ? question : {};
    var section = el("section", "lc-answer");
    var answerLine = el("div", "lc-answer-line");
    answerLine.appendChild(el("span", "lc-label", "答案"));
    var answerBody = el("div", "lc-answer-body");
    var answer = global.JzoLectureCore.answerText(doc);
    if (answer) {
      appendBody(answerBody, answer);
    } else {
      answerBody.appendChild(el("span", "lc-placeholder", "（暂无答案）"));
    }
    answerLine.appendChild(answerBody);
    var finalText = global.JzoLectureCore.answerFinal(doc);
    if (finalText && finalText !== answer) {
      answerLine.appendChild(el("span", "lc-answer-final", "结论：" + finalText));
    }
    section.appendChild(answerLine);

    var solutions = global.JzoLectureCore.buildSolutions(doc);
    if (!solutions.length) {
      section.appendChild(el("p", "lc-placeholder", "暂无解析"));
    } else {
      var wrap = el("div", "lc-solutions");
      solutions.forEach(function (item) {
        var card = el("article", "lc-solution" + (item.is_primary ? " is-primary" : ""));
        var head = el("header", "lc-solution-head");
        var title = el("h3", "lc-solution-title", item.title || (item.is_primary ? "主解" : "解析"));
        head.appendChild(title);
        if (item.is_primary) {
          head.appendChild(el("span", "lc-badge lc-badge-primary", "主解"));
        }
        card.appendChild(head);
        var body = el("div", "lc-solution-body");
        appendBody(body, item.content);
        card.appendChild(body);
        wrap.appendChild(card);
      });
      section.appendChild(wrap);
    }

    var solutionImages = (Array.isArray(doc.images) ? doc.images : []).filter(function (image) {
      return image && image.role === "solution";
    });
    var strip = imageStrip(solutionImages, "解析配图");
    if (strip) section.appendChild(strip);
    return section;
  }

  global.JzoLectureRich = {
    appendBody: appendBody,
    appendInline: appendInline,
    buildAnswerView: buildAnswerView,
    buildStemOptionsView: buildStemOptionsView,
    el: el,
    imageNode: imageNode,
    imageUri: imageUri,
    mathNode: mathNode,
    safeUri: safeUri
  };
})(window);
