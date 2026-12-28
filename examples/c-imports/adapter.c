/* The compiler includes the generated prototypes before this file. */
struct c100_record_Sample c100_import_adjust(struct c100_record_Sample sample,
                                             uint8_t *bytes, size_t length, int16_t delta) {
    for (size_t i=0;i<length;++i) bytes[i]+=sample.field_tag;
    if ((delta > 0 && sample.field_count <= INT32_MAX - delta) ||
        (delta <= 0 && sample.field_count >= INT32_MIN - delta))
        sample.field_count+=delta;
    sample.field_gain*=2;
    return sample;
}
