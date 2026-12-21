//! Exact saved-paint leaf counting for the existing Universal Slicer MCP.
//! Wire behavior is ported from first-party native_paint.py, not upstream code.
const STATES: usize = 33;

fn nibble(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

/// Walk the reverse-serialized tree, keeping the exact original token bytes.
/// The callback receives each token in its original (forward) byte order.
fn walk(value: &[u8], mut visit: impl FnMut(&[u8], Option<u8>) -> Option<()>) -> Option<()> {
    let mut end = value.len();
    let mut pending = 1usize;
    while pending != 0 {
        let start = end;
        end = end.checked_sub(1)?;
        let code = nibble(value[end])?;
        pending -= 1;
        let split = code & 3;
        let mut state = code >> 2;
        if split != 0 {
            if split != 3 && state == 3 {
                return None;
            }
            pending = pending.checked_add(usize::from(split) + 1)?;
            visit(&value[end..start], None)?;
            continue;
        }
        if state == 3 {
            end = end.checked_sub(1)?;
            state = 3 + nibble(value[end])?;
            if state == 18 {
                end = end.checked_sub(1)?;
                state = 18 + nibble(value[end])?;
            }
        }
        if usize::from(state) >= STATES {
            return None;
        }
        visit(&value[end..start], Some(state))?;
    }
    if end != 0 {
        return None;
    }
    Some(())
}

pub fn leaf_counts(value: &[u8]) -> Option<[u64; STATES]> {
    let mut counts = [0; STATES];
    let value = if value.is_empty() { b"0" } else { value };
    walk(value, |_, state| {
        if let Some(state) = state {
            counts[usize::from(state)] += 1;
        }
        Some(())
    })?;
    Some(counts)
}

const KEEP: u8 = 255;
const HEX: &[u8; 16] = b"0123456789ABCDEF";

fn reverse_leaf(state: u8, out: &mut Vec<u8>) {
    match state {
        0..=2 => out.push(HEX[usize::from(state * 4)]),
        3..=17 => {
            out.push(b'C');
            out.push(HEX[usize::from(state - 3)]);
        }
        18..=32 => {
            out.extend_from_slice(b"CF");
            out.push(HEX[usize::from(state - 18)]);
        }
        _ => unreachable!("validated mapping"),
    }
}

/// Simultaneous remap with a fixed 33-entry mapping (255 means unchanged).
/// Never changes a split header, leaf order or unmapped token spelling.
/// Empty strings represent an unpainted face. No partial output is exposed
/// for a malformed batch.
pub fn remap_batch(input: &[u8], mapping: &[u8; STATES]) -> Option<Vec<u8>> {
    if mapping
        .iter()
        .any(|&v| v != KEEP && usize::from(v) >= STATES)
    {
        return None;
    }
    if input.is_empty() {
        return Some(Vec::new());
    }
    if input.last() != Some(&0) {
        return None;
    }
    let mut output = Vec::with_capacity(input.len());
    for face in input[..input.len() - 1].split(|&b| b == 0) {
        let start = output.len();
        let value = if face.is_empty() { b"0" } else { face };
        walk(value, |token, state| {
            if let Some(state) = state {
                let mapped = mapping[usize::from(state)];
                if mapped != KEEP {
                    reverse_leaf(mapped, &mut output);
                    return Some(());
                }
            }
            output.extend(token.iter().rev().copied());
            Some(())
        })?;
        output[start..].reverse();
        if &output[start..] == b"0" {
            output.truncate(start);
        }
        output.push(0);
    }
    Some(output)
}

/// Additive ABI 1 entry point. An earlier ABI 1 library may lack this symbol.
/// # Safety
/// input points to len readable bytes (or len=0); mapping points to 33 readable
/// bytes; output points to cap writable bytes; written points to an aligned
/// writable usize. All regions must be nonoverlapping.
#[no_mangle]
pub unsafe extern "C" fn vf_slicer_paint_remap(
    input: *const u8,
    len: usize,
    mapping: *const u8,
    mapping_len: usize,
    output: *mut u8,
    cap: usize,
    written: *mut usize,
) -> i32 {
    if mapping.is_null()
        || mapping_len != STATES
        || output.is_null()
        || written.is_null()
        || len > isize::MAX as usize
        || cap > isize::MAX as usize
        || (len != 0 && input.is_null())
    {
        return 1;
    }
    // SAFETY: caller supplies the documented readable/writable regions.
    unsafe { *written = 0 };
    let bytes = if len == 0 {
        &[]
    } else {
        unsafe { std::slice::from_raw_parts(input, len) }
    };
    let map = unsafe { &*mapping.cast::<[u8; STATES]>() };
    let Some(result) = remap_batch(bytes, map) else {
        return 2;
    };
    if result.len() > cap {
        return 3;
    }
    // SAFETY: capacity checked above; Vec owns its independent buffer.
    unsafe {
        std::ptr::copy_nonoverlapping(result.as_ptr(), output, result.len());
        *written = result.len();
    }
    0
}

/// NUL-terminated face strings; empty face string represents state zero.
/// Malformed face encodings count as invalid; framing errors fail the batch.
pub fn summarize(input: &[u8]) -> Option<[u64; STATES + 1]> {
    let mut out = [0; STATES + 1];
    if input.is_empty() {
        return Some(out);
    }
    if input.last() != Some(&0) {
        return None;
    }
    for face in input[..input.len() - 1].split(|&b| b == 0) {
        match leaf_counts(face) {
            Some(counts) => {
                for (dst, n) in out[..STATES].iter_mut().zip(counts) {
                    *dst = dst.checked_add(n)?;
                }
            }
            None => out[STATES] = out[STATES].checked_add(1)?,
        }
    }
    Some(out)
}

#[no_mangle]
pub extern "C" fn vf_slicer_paint_abi() -> u32 {
    1
}

/// # Safety
/// input must refer to len readable bytes (or len=0); output must refer to
/// 34 aligned writable u64 values, with no overlap with input.
#[no_mangle]
pub unsafe extern "C" fn vf_slicer_paint_summary(
    input: *const u8,
    len: usize,
    output: *mut u64,
    output_len: usize,
) -> i32 {
    if output.is_null()
        || output_len != STATES + 1
        || len > isize::MAX as usize
        || (len != 0 && input.is_null())
    {
        return 1;
    }
    let bytes = if len == 0 {
        &[]
    } else {
        // SAFETY: caller supplies the readable buffer and its length.
        unsafe { std::slice::from_raw_parts(input, len) }
    };
    let Some(counts) = summarize(bytes) else {
        return 2;
    };
    // SAFETY: caller supplies the correctly sized, nonoverlapping output buffer.
    unsafe {
        std::ptr::copy_nonoverlapping(counts.as_ptr(), output, counts.len());
    }
    0
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn leaf_and_split() {
        assert_eq!(leaf_counts(b"").unwrap()[0], 1);
        assert_eq!(leaf_counts(b"4").unwrap()[1], 1);
        assert_eq!(leaf_counts(b"EFC").unwrap()[32], 1);
        let c = leaf_counts(b"8402").unwrap();
        assert_eq!((c[0], c[1], c[2]), (1, 1, 1));
    }
    #[test]
    fn malformed() {
        for bad in [
            b"1".as_slice(),
            b"C",
            b"FC",
            b"FFC",
            b"00",
            b"D",
            b"g",
            b"\xff",
        ] {
            assert!(leaf_counts(bad).is_none(), "{bad:?}");
        }
    }
    #[test]
    fn remap_exact_and_invalid() {
        let mut mapping = [KEEP; STATES];
        mapping[1] = 2;
        mapping[2] = 1;
        assert_eq!(
            remap_batch(b"841\x0088443\0", &mapping).unwrap(),
            b"481\x0044883\0"
        );
        mapping[1] = 18;
        mapping[2] = KEEP;
        assert_eq!(remap_batch(b"841\0", &mapping).unwrap(), b"80FC1\0");
        mapping[0] = 32;
        assert_eq!(remap_batch(b"\0", &mapping).unwrap(), b"EFC\0");
        mapping[1] = 0;
        assert_eq!(remap_batch(b"4\0", &mapping).unwrap(), b"\0");
        for malformed in [b"4".as_slice(), b"4\0C\0", b"00\0", b"ZZ\0", b"D\0"] {
            assert!(remap_batch(malformed, &mapping).is_none());
        }
        mapping[32] = 33;
        assert!(remap_batch(b"4\0", &mapping).is_none());
    }

    #[test]
    fn remap_ffi_capacity_and_no_partial_output() {
        let mut map = [KEEP; STATES];
        map[0] = 32;
        let mut out = [0xaa; 8];
        let mut written = usize::MAX;
        let input = b"\0";
        let status = unsafe {
            vf_slicer_paint_remap(
                input.as_ptr(),
                input.len(),
                map.as_ptr(),
                map.len(),
                out.as_mut_ptr(),
                3,
                &mut written,
            )
        };
        assert_eq!(status, 3);
        assert_eq!(written, 0);
        assert_eq!(out, [0xaa; 8]);
        let status = unsafe {
            vf_slicer_paint_remap(
                input.as_ptr(),
                input.len(),
                map.as_ptr(),
                map.len(),
                out.as_mut_ptr(),
                out.len(),
                &mut written,
            )
        };
        assert_eq!(status, 0);
        assert_eq!(&out[..written], b"EFC\0");
        let bad = b"4\0C\0";
        let before = out;
        let status = unsafe {
            vf_slicer_paint_remap(
                bad.as_ptr(),
                bad.len(),
                map.as_ptr(),
                map.len(),
                out.as_mut_ptr(),
                out.len(),
                &mut written,
            )
        };
        assert_eq!(status, 2);
        assert_eq!(written, 0);
        assert_eq!(out, before);
    }
    #[test]
    fn batches() {
        let c = summarize(b"4\0\0C\08402\0").unwrap();
        assert_eq!((c[0], c[1], c[2], c[33]), (2, 2, 1, 1));
        assert_eq!(summarize(b"").unwrap(), [0; 34]);
        assert!(summarize(b"4").is_none());
    }
}
