// native-mirror — the strict JSON of mirror_json.h.

#include "mirror_json.h"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cerrno>

namespace mirror::json {

const Value* Value::Find(const std::string& key) const {
  for (const Member& member : members_) {
    if (member.first == key) return &member.second;
  }
  return nullptr;
}

std::string Value::String(const std::string& key) const {
  const Value* found = Find(key);
  return found && found->IsString() ? found->AsString() : std::string();
}

Value& Value::Set(const std::string& key, Value value) {
  type_ = Type::kObject;
  for (Member& member : members_) {
    if (member.first == key) {
      member.second = std::move(value);
      return *this;
    }
  }
  members_.emplace_back(key, std::move(value));
  return *this;
}

Value& Value::Push(Value value) {
  type_ = Type::kArray;
  items_.push_back(std::move(value));
  return *this;
}

namespace {

void QuoteTo(const std::string& text, std::string* out) {
  out->push_back('"');
  for (const char raw : text) {
    const unsigned char ch = static_cast<unsigned char>(raw);
    switch (ch) {
      case '"': out->append("\\\""); break;
      case '\\': out->append("\\\\"); break;
      case '\n': out->append("\\n"); break;
      case '\r': out->append("\\r"); break;
      case '\t': out->append("\\t"); break;
      case '\b': out->append("\\b"); break;
      case '\f': out->append("\\f"); break;
      default:
        if (ch < 0x20) {
          char escaped[8];
          std::snprintf(escaped, sizeof(escaped), "\\u%04x", ch);
          out->append(escaped);
        } else {
          out->push_back(raw);
        }
    }
  }
  out->push_back('"');
}

}  // namespace

std::string Quote(const std::string& text) {
  std::string out;
  QuoteTo(text, &out);
  return out;
}

void Value::DumpTo(std::string* out) const {
  switch (type_) {
    case Type::kNull: out->append("null"); return;
    case Type::kBool: out->append(bool_ ? "true" : "false"); return;
    case Type::kNumber: {
      if (whole_) {
        out->append(std::to_string(integer_));
      } else if (!std::isfinite(number_)) {
        out->append("null");  // JSON has no NaN or infinity
      } else {
        char text[32];
        std::snprintf(text, sizeof(text), "%.17g", number_);
        out->append(text);
      }
      return;
    }
    case Type::kString: QuoteTo(string_, out); return;
    case Type::kArray: {
      out->push_back('[');
      for (size_t i = 0; i < items_.size(); ++i) {
        if (i) out->push_back(',');
        items_[i].DumpTo(out);
      }
      out->push_back(']');
      return;
    }
    case Type::kObject: {
      out->push_back('{');
      for (size_t i = 0; i < members_.size(); ++i) {
        if (i) out->push_back(',');
        QuoteTo(members_[i].first, out);
        out->push_back(':');
        members_[i].second.DumpTo(out);
      }
      out->push_back('}');
      return;
    }
  }
}

std::string Value::Dump() const {
  std::string out;
  DumpTo(&out);
  return out;
}

// --- parsing ---------------------------------------------------------------------------------------------

class Parser {
 public:
  Parser(const std::string& text, int max_depth) : text_(text), max_depth_(max_depth) {}

  bool Document(Value* out) {
    Space();
    if (!Any(out, 0)) return false;
    Space();
    return at_ == text_.size();
  }

 private:
  bool Done() const { return at_ >= text_.size(); }
  char Peek() const { return text_[at_]; }

  void Space() {
    while (!Done() && (Peek() == ' ' || Peek() == '\t' || Peek() == '\n' || Peek() == '\r')) ++at_;
  }

  bool Word(const char* word) {
    for (size_t i = 0; word[i]; ++i) {
      if (at_ + i >= text_.size() || text_[at_ + i] != word[i]) return false;
    }
    at_ += std::char_traits<char>::length(word);
    return true;
  }

  bool Any(Value* out, int depth) {
    if (Done() || depth > max_depth_) return false;
    switch (Peek()) {
      case '{': return ObjectValue(out, depth);
      case '[': return ArrayValue(out, depth);
      case '"': out->type_ = Value::Type::kString; return StringValue(&out->string_);
      case 't': if (!Word("true")) return false; *out = Value(true); return true;
      case 'f': if (!Word("false")) return false; *out = Value(false); return true;
      case 'n': if (!Word("null")) return false; *out = Value(); return true;
      default: return NumberValue(out);
    }
  }

  bool ObjectValue(Value* out, int depth) {
    ++at_;
    *out = Value::Object();
    Space();
    if (!Done() && Peek() == '}') { ++at_; return true; }
    for (;;) {
      Space();
      if (Done() || Peek() != '"') return false;
      std::string key;
      if (!StringValue(&key)) return false;
      if (out->Find(key)) return false;  // a duplicate key means two readers could disagree
      Space();
      if (Done() || Peek() != ':') return false;
      ++at_;
      Space();
      Value member;
      if (!Any(&member, depth + 1)) return false;
      out->members_.emplace_back(std::move(key), std::move(member));
      Space();
      if (Done()) return false;
      if (Peek() == ',') { ++at_; continue; }
      if (Peek() == '}') { ++at_; return true; }
      return false;
    }
  }

  bool ArrayValue(Value* out, int depth) {
    ++at_;
    *out = Value::Array();
    Space();
    if (!Done() && Peek() == ']') { ++at_; return true; }
    for (;;) {
      Space();
      Value item;
      if (!Any(&item, depth + 1)) return false;
      out->items_.push_back(std::move(item));
      Space();
      if (Done()) return false;
      if (Peek() == ',') { ++at_; continue; }
      if (Peek() == ']') { ++at_; return true; }
      return false;
    }
  }

  static void Append(uint32_t code, std::string* out) {
    if (code < 0x80) {
      out->push_back(static_cast<char>(code));
    } else if (code < 0x800) {
      out->push_back(static_cast<char>(0xC0 | (code >> 6)));
      out->push_back(static_cast<char>(0x80 | (code & 0x3F)));
    } else if (code < 0x10000) {
      out->push_back(static_cast<char>(0xE0 | (code >> 12)));
      out->push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
      out->push_back(static_cast<char>(0x80 | (code & 0x3F)));
    } else {
      out->push_back(static_cast<char>(0xF0 | (code >> 18)));
      out->push_back(static_cast<char>(0x80 | ((code >> 12) & 0x3F)));
      out->push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
      out->push_back(static_cast<char>(0x80 | (code & 0x3F)));
    }
  }

  bool Hex4(uint32_t* out) {
    if (at_ + 4 > text_.size()) return false;
    uint32_t value = 0;
    for (int i = 0; i < 4; ++i) {
      const char ch = text_[at_++];
      value <<= 4;
      if (ch >= '0' && ch <= '9') value |= ch - '0';
      else if (ch >= 'a' && ch <= 'f') value |= ch - 'a' + 10;
      else if (ch >= 'A' && ch <= 'F') value |= ch - 'A' + 10;
      else return false;
    }
    *out = value;
    return true;
  }

  // One UTF-8 sequence starting at at_, checked for overlong forms and surrogates.
  bool Utf8(std::string* out) {
    const unsigned char lead = static_cast<unsigned char>(text_[at_]);
    int length = 0;
    uint32_t code = 0;
    if (lead >= 0xC2 && lead <= 0xDF) { length = 2; code = lead & 0x1F; }
    else if (lead >= 0xE0 && lead <= 0xEF) { length = 3; code = lead & 0x0F; }
    else if (lead >= 0xF0 && lead <= 0xF4) { length = 4; code = lead & 0x07; }
    else return false;
    if (at_ + length > text_.size()) return false;
    for (int i = 1; i < length; ++i) {
      const unsigned char next = static_cast<unsigned char>(text_[at_ + i]);
      if ((next & 0xC0) != 0x80) return false;
      code = (code << 6) | (next & 0x3F);
    }
    if ((length == 3 && (code < 0x800 || (code >= 0xD800 && code <= 0xDFFF))) ||
        (length == 4 && (code < 0x10000 || code > 0x10FFFF))) {
      return false;
    }
    out->append(text_, at_, length);
    at_ += length;
    return true;
  }

  bool StringValue(std::string* out) {
    ++at_;  // the opening quote
    out->clear();
    while (!Done()) {
      const unsigned char ch = static_cast<unsigned char>(Peek());
      if (ch == '"') { ++at_; return true; }
      if (ch < 0x20) return false;
      if (ch >= 0x80) {
        if (!Utf8(out)) return false;
        continue;
      }
      if (ch != '\\') { out->push_back(static_cast<char>(ch)); ++at_; continue; }
      ++at_;
      if (Done()) return false;
      const char escape = text_[at_++];
      switch (escape) {
        case '"': out->push_back('"'); break;
        case '\\': out->push_back('\\'); break;
        case '/': out->push_back('/'); break;
        case 'b': out->push_back('\b'); break;
        case 'f': out->push_back('\f'); break;
        case 'n': out->push_back('\n'); break;
        case 'r': out->push_back('\r'); break;
        case 't': out->push_back('\t'); break;
        case 'u': {
          uint32_t code = 0;
          if (!Hex4(&code)) return false;
          if (code >= 0xD800 && code <= 0xDBFF) {
            uint32_t low = 0;
            if (!Word("\\u") || !Hex4(&low) || low < 0xDC00 || low > 0xDFFF) return false;
            code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00);
          } else if (code >= 0xDC00 && code <= 0xDFFF) {
            return false;  // a lone low surrogate
          }
          Append(code, out);
          break;
        }
        default: return false;
      }
    }
    return false;
  }

  bool NumberValue(Value* out) {
    const size_t start = at_;
    bool whole = true;
    if (!Done() && Peek() == '-') ++at_;
    if (Done()) return false;
    if (Peek() == '0') {
      ++at_;
    } else if (Peek() >= '1' && Peek() <= '9') {
      while (!Done() && Peek() >= '0' && Peek() <= '9') ++at_;
    } else {
      return false;
    }
    if (!Done() && Peek() == '.') {
      whole = false;
      ++at_;
      if (Done() || Peek() < '0' || Peek() > '9') return false;
      while (!Done() && Peek() >= '0' && Peek() <= '9') ++at_;
    }
    if (!Done() && (Peek() == 'e' || Peek() == 'E')) {
      whole = false;
      ++at_;
      if (!Done() && (Peek() == '+' || Peek() == '-')) ++at_;
      if (Done() || Peek() < '0' || Peek() > '9') return false;
      while (!Done() && Peek() >= '0' && Peek() <= '9') ++at_;
    }
    const std::string literal = text_.substr(start, at_ - start);
    out->type_ = Value::Type::kNumber;
    out->number_ = std::strtod(literal.c_str(), nullptr);
    out->whole_ = false;
    if (whole) {
      errno = 0;
      const long long integer = std::strtoll(literal.c_str(), nullptr, 10);
      if (errno != ERANGE) {
        out->integer_ = integer;
        out->whole_ = true;
      }
    }
    return true;
  }

  const std::string& text_;
  const int max_depth_;
  size_t at_ = 0;
};

bool Parse(const std::string& text, Value* out, int max_depth) {
  Value parsed;
  Parser parser(text, max_depth);
  if (!parser.Document(&parsed)) return false;
  *out = std::move(parsed);
  return true;
}

}  // namespace mirror::json
