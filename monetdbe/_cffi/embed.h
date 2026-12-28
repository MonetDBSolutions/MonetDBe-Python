typedef int64_t monetdbe_cnt;

typedef struct {
 unsigned char day;
 unsigned char month;
 short year;
} monetdbe_data_date;

typedef struct {
 unsigned int ms;
 unsigned char seconds;
 unsigned char minutes;
 unsigned char hours;
} monetdbe_data_time;

typedef struct {
 monetdbe_data_date date;
 monetdbe_data_time time;
} monetdbe_data_timestamp;

typedef struct {
 size_t size;
 char* data;
} monetdbe_data_blob;

typedef enum {
 monetdbe_bool, monetdbe_int8_t, monetdbe_int16_t, monetdbe_int32_t, monetdbe_int64_t,
 monetdbe_size_t, monetdbe_float, monetdbe_double,
 monetdbe_str, monetdbe_blob,
 monetdbe_date, monetdbe_time, monetdbe_timestamp,
 monetdbe_type_unknown,
 /* the values depend on MonetDB being built with 128 bit integers */
 ...
} monetdbe_types;

typedef struct {
 char* name;
 unsigned int scale;
 unsigned int digits;
} monetdbe_sql_type;

typedef struct {
 monetdbe_types type;
 monetdbe_sql_type sql_type;
 void *data;
 size_t count;
 char* name;
} monetdbe_column;

typedef struct {
 size_t nparam;
 monetdbe_types *type;
} monetdbe_statement;

typedef struct {
 monetdbe_cnt nrows;
 size_t ncols;
 char *name;
 monetdbe_cnt last_id;
} monetdbe_result;

typedef void* monetdbe_database;

typedef struct {
 const char *host;
 int port;
 const char *database;
 const char *username;
 const char *password;
 const char *lang;
} monetdbe_remote;

typedef struct {
 const char* host;
 const char* port;
 const char* usock;
} monetdbe_mapi_server;

typedef struct {
 int memorylimit;
 int querytimeout;
 int sessiontimeout;
 int nr_threads;
 bool no_int128;
 monetdbe_remote* remote;
 monetdbe_mapi_server* mapi_server;
 const char *trace_file;
 ...;
} monetdbe_options;

extern const char *monetdbe_version(void);

extern int monetdbe_open(monetdbe_database *db, char *url, monetdbe_options *opts);

extern int monetdbe_close(monetdbe_database db);

extern char* monetdbe_error(monetdbe_database db);

extern char* monetdbe_get_autocommit(monetdbe_database dbhdl, int* result);
extern char* monetdbe_set_autocommit(monetdbe_database dbhdl, int value);
extern int monetdbe_in_transaction(monetdbe_database dbhdl);

extern char* monetdbe_query(monetdbe_database dbhdl, char* query, monetdbe_result** result, monetdbe_cnt* affected_rows);
extern char* monetdbe_result_fetch(monetdbe_result *mres, monetdbe_column** res, size_t column_index);
extern char* monetdbe_cleanup_result(monetdbe_database dbhdl, monetdbe_result* result);

extern char* monetdbe_prepare(monetdbe_database dbhdl, char *query, monetdbe_statement **stmt, monetdbe_result** result);
extern char* monetdbe_bind(monetdbe_statement *stmt, void *data, size_t parameter_nr);
extern char* monetdbe_execute(monetdbe_statement *stmt, monetdbe_result **result, monetdbe_cnt* affected_rows);
extern char* monetdbe_cleanup_statement(monetdbe_database dbhdl, monetdbe_statement *stmt);

extern char* monetdbe_append(monetdbe_database dbhdl, const char* schema, const char* table, monetdbe_column **input, size_t column_count);
extern const void* monetdbe_null(monetdbe_database dbhdl, monetdbe_types t);

extern char* monetdbe_get_columns(monetdbe_database dbhdl, const char* schema_name, const char *table_name, size_t *column_count, monetdbe_column **columns);

extern char* monetdbe_load_extension(monetdbe_database dbhdl, const char *file);

extern char* monetdbe_dump_database(monetdbe_database dbhdl, const char *backupfile);
extern char* monetdbe_dump_table(monetdbe_database dbhdl, const char *schema_name, const char *table_name, const char *backupfile);

extern const char* monetdbe_get_mapi_port(void);

/* helpers defined in native_utilities.c */
static int mbe_int128_type(void);
static void mbe_split_strings(char **output, size_t count, char *joined, const char *mask);
static size_t mbe_joined_size(char **strings, size_t count);
static void mbe_join_strings(char **strings, size_t count, char *output);
