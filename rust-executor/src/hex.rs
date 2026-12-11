//! 极小的十六进制编解码。
//!
//! microVM 的控制通道是 vsock 上的一行行 JSON：输入文件要传进 guest，
//! 产物要传回宿主。JSON 只能装文本，二进制内容必须先编码。
//!
//! 这里选十六进制而不是 base64，理由只有一条：**不引入依赖**。
//! 体积上多 33%，但输入总量有上限（见 `firecracker::MAX_INPUT_BYTES`），
//! 换来的是「编解码各二十行、不需要第三方 crate」——这比省几个字节重要。
//!
//! 解码端必须严格：出现非十六进制字符、奇数长度、大小写混写都直接报错。
//! 宽松解码（比如 `from_str_radix` 逐段猜）会让「产物内容被悄悄改写」变成静默故障。

/// 编码成小写十六进制。
pub fn encode(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        out.push(DIGITS[(byte >> 4) as usize] as char);
        out.push(DIGITS[(byte & 0x0f) as usize] as char);
    }
    out
}

/// 解码十六进制。输入必须是偶数长度、只含 `0-9a-f`（小写）。
#[cfg(any(unix, test))]
pub fn decode(text: &str) -> Result<Vec<u8>, String> {
    let bytes = text.as_bytes();
    if bytes.len() % 2 != 0 {
        return Err(format!("十六进制长度必须是偶数（实际 {}）", bytes.len()));
    }
    let mut out = Vec::with_capacity(bytes.len() / 2);
    let mut index = 0;
    while index < bytes.len() {
        let high = nibble(bytes[index])?;
        let low = nibble(bytes[index + 1])?;
        out.push((high << 4) | low);
        index += 2;
    }
    Ok(out)
}

#[cfg(any(unix, test))]
fn nibble(byte: u8) -> Result<u8, String> {
    match byte {
        b'0'..=b'9' => Ok(byte - b'0'),
        b'a'..=b'f' => Ok(byte - b'a' + 10),
        other => Err(format!(
            "非法的十六进制字符：{:?}（只接受小写 0-9a-f）",
            other as char
        )),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trips_binary_content() {
        let raw: Vec<u8> = (0u8..=255).collect();
        let encoded = encode(&raw);
        assert_eq!(encoded.len(), raw.len() * 2);
        assert_eq!(decode(&encoded).unwrap(), raw);
    }

    #[test]
    fn rejects_odd_length_and_bad_characters() {
        assert!(decode("abc").unwrap_err().contains("偶数"));
        assert!(decode("zz").is_err());
        // 大写不接收：宁可报错，也不猜调用方意图
        assert!(decode("AABB").is_err());
    }

    #[test]
    fn empty_is_valid() {
        assert_eq!(encode(&[]), "");
        assert_eq!(decode("").unwrap(), Vec::<u8>::new());
    }
}
