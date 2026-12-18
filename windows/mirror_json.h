// native-mirror — JSON for the Windows client and its extensions.
//
// Win32 has no JSON parser, and the channel must read what the page sends without trusting it, so this is a
// small strict one: RFC 8259 only (no comments, no trailing commas, no single quotes), valid UTF-8, a depth
// limit, and duplicate keys refused. Numbers keep whether they were written as a whole number, which is how the
// channel tells an `id` of 7 from 7.5.

#pragma once

#include <cstdint>
#include <string>
#include <utility>
#include <vector>

namespace mirror::json {

class Value {
 public:
  enum class Type { kNull, kBool, kNumber, kString, kArray, kObject };
  using Member = std::pair<std::string, Value>;

  Value() = default;
  Value(std::nullptr_t) {}
  Value(bool value) : type_(Type::kBool), bool_(value) {}
  Value(int value) : Value(static_cast<int64_t>(value)) {}
  Value(int64_t value)
      : type_(Type::kNumber), number_(static_cast<double>(value)), integer_(value), whole_(true) {}
  Value(uint64_t value) : Value(static_cast<int64_t>(value)) {}
  Value(double value) : type_(Type::kNumber), number_(value) {}
  Value(const char* value) : type_(Type::kString), string_(value) {}
  Value(std::string value) : type_(Type::kString), string_(std::move(value)) {}

  static Value Array() { Value out; out.type_ = Type::kArray; return out; }
  static Value Object() { Value out; out.type_ = Type::kObject; return out; }

  Type type() const { return type_; }
  bool IsNull() const { return type_ == Type::kNull; }
  bool IsBool() const { return type_ == Type::kBool; }
  bool IsNumber() const { return type_ == Type::kNumber; }
  bool IsString() const { return type_ == Type::kString; }
  bool IsArray() const { return type_ == Type::kArray; }
  bool IsObject() const { return type_ == Type::kObject; }

  bool AsBool() const { return bool_; }
  double AsNumber() const { return number_; }
  const std::string& AsString() const { return string_; }

  // True, with the value, for a number written without fraction or exponent that fits in 64 bits.
  bool AsInteger(int64_t* out) const {
    if (type_ != Type::kNumber || !whole_) return false;
    *out = integer_;
    return true;
  }

  const std::vector<Value>& Items() const { return items_; }
  const std::vector<Member>& Members() const { return members_; }

  // The member called `key` of an object, or nullptr.
  const Value* Find(const std::string& key) const;
  // The member as a string, or "" when it is missing or not a string.
  std::string String(const std::string& key) const;

  // Builders. Set replaces a member of the same name; both return *this for chaining.
  Value& Set(const std::string& key, Value value);
  Value& Push(Value value);

  // Compact JSON text, UTF-8.
  std::string Dump() const;

 private:
  friend class Parser;
  void DumpTo(std::string* out) const;

  Type type_ = Type::kNull;
  bool bool_ = false;
  double number_ = 0;
  int64_t integer_ = 0;
  bool whole_ = false;
  std::string string_;
  std::vector<Value> items_;
  std::vector<Member> members_;
};

// Parses `text` into `out`. False, with `out` untouched, for anything that is not one strict JSON value.
bool Parse(const std::string& text, Value* out, int max_depth = 32);

// `text` as a JSON string literal, quotes included.
std::string Quote(const std::string& text);

}  // namespace mirror::json
