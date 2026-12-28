#include <string.h>
#include "monetdb/monetdbe.h"

/* The value of monetdbe_int128_t, or -1 if MonetDB is built without 128 bit integers. */
static int
mbe_int128_type(void)
{
#ifdef HAVE_HGE
	return (int) monetdbe_int128_t;
#else
	return -1;
#endif
}

/* Point every output at its string in a buffer of '\0' terminated strings. Masked strings become NULL. */
static void
mbe_split_strings(char **output, size_t count, char *joined, const char *mask)
{
	for (size_t i = 0; i < count; i++) {
		output[i] = mask[i] ? NULL : joined;
		joined += strlen(joined) + 1;
	}
}

/* The number of bytes mbe_join_strings() writes. */
static size_t
mbe_joined_size(char **strings, size_t count)
{
	size_t size = 0;
	for (size_t i = 0; i < count; i++)
		size += (strings[i] ? strlen(strings[i]) : 0) + 1;
	return size;
}

/* The reverse of mbe_split_strings(). A NULL is written as an empty string. */
static void
mbe_join_strings(char **strings, size_t count, char *output)
{
	for (size_t i = 0; i < count; i++) {
		size_t size = strings[i] ? strlen(strings[i]) : 0;
		if (size)
			memcpy(output, strings[i], size);
		output[size] = '\0';
		output += size + 1;
	}
}
