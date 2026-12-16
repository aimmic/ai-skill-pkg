package cn.linkey.rulelib.S001;

import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.util.Base64;
import java.util.Collections;
import java.util.HashMap;
import java.util.Locale;

import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;
import javax.tools.JavaCompiler;
import javax.tools.StandardJavaFileManager;
import javax.tools.ToolProvider;

import org.dom4j.DocumentHelper;
import org.dom4j.Element;

import cn.linkey.dao.PoolManagerDruid;
import cn.linkey.dao.Rdb;
import cn.linkey.dao.RdbCache;
import cn.linkey.doc.Document;
import cn.linkey.factory.BeanCtx;
import cn.linkey.factory.DyJavaFileObject;
import cn.linkey.rule.LinkeyRule;
import cn.linkey.util.Tools;

/**
 * Synchronizes existing page/form content and Java rule source. Apply locks the row,
 * checks old field hashes, verifies and commits the write, then invalidates cache.
 * Base64 payloads preserve apostrophes through WF_RunRule's Rdb.formatArg processing.
 *
 * @author Aimic
 * @since 2026-11-11
 */
public class R_S001_BImportXml implements LinkeyRule {
    private static final int MAX_FIELD_BYTES = 16 * 1024 * 1024;

    @Override
    public String run(HashMap<String, Object> params) throws Exception {
        HttpServletResponse response = BeanCtx.getResponse();
        if (response != null) {
            response.setContentType("application/xml;charset=UTF-8");
            response.setHeader("Cache-Control", "no-store");
        }
        Connection conn = null;
        boolean committed = false;
        try {
            BeanCtx.out("+++++>>bpm xml import start");
            String user = BeanCtx.getUserid();
            if (Tools.isBlank(user) || "Anonymous".equalsIgnoreCase(user)) {
                return error(401, "FORBIDDEN");
            }
            HttpServletRequest request = BeanCtx.getRequest();
            String action = parameter(params, "action");
            boolean initializing = "init".equals(action);
            String kind = parameter(params, "target_type");
            BeanCtx.out("+++++>>bpm xml import kind:"+kind);
            boolean javaRule = "rule".equals(kind);
            if (request != null && !"POST".equalsIgnoreCase(request.getMethod())) {
                return error(405, "POST_REQUIRED");
            }
            String table, numberField, bodyField, prefix;
            if ("page".equals(kind)) {
                table = "BPM_PAGELIST"; numberField = "PAGENUM"; bodyField = "PAGEBODY"; prefix = "P_";
            } else if ("form".equals(kind)) {
                table = "BPM_FORMLIST"; numberField = "FORMNUMBER"; bodyField = "FORMBODY"; prefix = "F_";
            } else if (javaRule) {
                table = "BPM_RULELIST"; numberField = "RULENUM"; bodyField = "RULECODE"; prefix = "R_";
            } else {
                return error(400, "INVALID_PARAMETERS");
            }
            String number = token(parameter(params, "target_num"));
            String id = initializing ? null : token(parameter(params, "record_id"));
            String appid = initializing ? optionalParameter(params, "appid") : parameter(params, "appid");
            if (appid != null) { token(appid); }
            if (!number.startsWith(prefix) || number.length() <= 2
                    || !(initializing || "read".equals(action) || "apply".equals(action))) {
                return error(400, "INVALID_PARAMETERS");
            }
            String desiredBody = null, desiredJs = null, expectedBody = null, expectedJs = null;
            String requestId = "";
            boolean writeBody = true, writeJs = !javaRule;
            if ("apply".equals(action)) {
                String only = optionalParameter(params, "only");
                if (only != null) {
                    if (javaRule || !("body".equals(only) || "jsheader".equals(only))) {
                        return error(400, "INVALID_PARAMETERS");
                    }
                    writeBody = "body".equals(only);
                    writeJs = !writeBody;
                }
                if (writeBody) {
                    String key = bodyField.toLowerCase(Locale.ROOT);
                    desiredBody = decode(parameter(params, key + "_b64"));
                    expectedBody = hashParameter(parameter(params, "expected_" + key + "_sha256"));
                }
                if (writeJs) {
                    desiredJs = decode(parameter(params, "jsheader_b64"));
                    expectedJs = hashParameter(parameter(params, "expected_jsheader_sha256"));
                }
                if (javaRule && Tools.isBlank(desiredBody)) {
                    return error(400, "INVALID_PARAMETERS");
                }
                requestId = token(parameter(params, "request_id"));
            }
            conn = newConnection();
            conn.setAutoCommit(false);
            if ("apply".equals(action) && !lock(conn, table, id)) {
                return error(404, "RECORD_NOT_FOUND");
            }
            Document doc;
            if (initializing) {
                String sql = "select * from " + table + " where " + numberField + "=?";
                if (appid != null) { sql += " and WF_APPID=?"; }
                Document[] matches = Rdb.getAllDocumentsBySql(conn, table, sql, 1, 2,
                        appid == null ? new Object[] { number } : new Object[] { number, appid });
                if (matches == null) { throw new IllegalStateException("Invalid initialization query"); }
                if (matches.length > 1) { return error(409, "AMBIGUOUS_TARGET"); }
                doc = matches.length == 0 ? null : matches[0];
            } else {
                doc = load(conn, table, id);
            }
            if (doc == null) {
                return error(404, "RECORD_NOT_FOUND");
            }
            if ((!initializing && !id.equals(doc.g("WF_OrUnid"))) || !number.equals(doc.g(numberField))
                    || (appid != null && !appid.equals(doc.g("WF_Appid")))) {
                return error(409, "IDENTITY_MISMATCH");
            }
            if (!doc.hasItem(bodyField) || (!javaRule && !doc.hasItem("JSHEADER"))) {
                return error(400, "INVALID_PARAMETERS");
            }
            String classPath = "";
            if (javaRule) {
                classPath = doc.g("ClassPath");
                BeanCtx.out("+++++>>bpm xml import classPath:"+classPath);
                if (!classPath.matches("\\p{javaJavaIdentifierStart}\\p{javaJavaIdentifierPart}*"
                        + "(?:\\.\\p{javaJavaIdentifierStart}\\p{javaJavaIdentifierPart}*)*")) {
                    return error(409, "RULE_UNSUPPORTED");
                }
            }
            if (initializing || "read".equals(action)) {
                return output(snapshot(doc, table, action, ""));
            }
            String oldBody = doc.g(bodyField);
            String oldJs = javaRule ? null : doc.g("JSHEADER");
            boolean same = (!writeBody || desiredBody.equals(oldBody)) && (!writeJs || desiredJs.equals(oldJs));
            if (!same && ((writeBody && !expectedBody.equals(sha256(oldBody)))
                    || (writeJs && !expectedJs.equals(sha256(oldJs))))) {
                return error(409, "VERSION_CONFLICT");
            }
            if (!same) {
                if (javaRule) {
                    JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
                    if (compiler == null) {
                        return error(503, "COMPILER_UNAVAILABLE");
                    }
                    if (!compiles(compiler, classPath, desiredBody)) {
                        return error(422, "RULE_COMPILE_FAILED");
                    }
                }
                if (writeBody) { doc.s(bodyField, desiredBody); }
                if (writeJs) { doc.s("JSHEADER", desiredJs); }
                BeanCtx.setDocNotEncode();
                if (doc.save(conn, table) < 1) {
                    throw new IllegalStateException("Save failed");
                }
                // Check persisted values on the same connection before committing.
                doc = load(conn, table, id);
                if (doc == null || !(writeBody ? desiredBody : oldBody).equals(doc.g(bodyField))
                        || (!javaRule && !(writeJs ? desiredJs : oldJs).equals(doc.g("JSHEADER")))) {
                    throw new IllegalStateException("Persisted field mismatch");
                }
            }
            String result = snapshot(doc, table, same ? "unchanged" : "applied", requestId);
            conn.commit();
            committed = true;
            // Repeat post-commit actions on an explicit retry even if the content already matches.
            RdbCache.remove("TempCache", number);
            if (javaRule) {
                RdbCache.remove("BPM_RuleList_ALL");
            }
            String hashes = javaRule ? "rulecode_sha256=" + sha256(desiredBody)
                    : (writeBody ? "body_sha256=" + sha256(desiredBody) : "")
                        + (writeBody && writeJs ? ";" : "")
                        + (writeJs ? "jsheader_sha256=" + sha256(desiredJs) : "");
            BeanCtx.userlog(id, "同步设计内容", "bpm-import-xml " + number + " request=" + requestId, hashes);
            return output(result);
        } catch (IllegalArgumentException ex) {
            return error(committed ? 500 : 400, committed ? "POST_COMMIT_FAILED" : "INVALID_PARAMETERS");
        } catch (Exception ex) {
            // Log only the exception type to avoid exposing source code, payloads or credentials.
            BeanCtx.out("+++++>>bpm xml import failed; committed=" + committed
                    + "; exception=" + ex.getClass().getName());
            return error(500, committed ? "POST_COMMIT_FAILED" : "SAVE_FAILED");
        } finally {
            if (conn != null) {
                try { if (!committed) { conn.rollback(); } }
                finally { conn.close(); }
            }
            BeanCtx.out("+++++>>bpm xml import end");
        }
    }

    private boolean compiles(JavaCompiler compiler, String classPath, String source) throws Exception {
        if (!declaresTargetType(compiler, classPath, source)) { return false; }
        try {
            // Validation uses the designer's compiler and keeps bytecode in memory.
            return "1".equals(BeanCtx.jmcode(source, classPath, false));
        } catch (LinkageError error) {
            // jmcode defines the compiled class in memory and can fail during linkage.
            BeanCtx.out("+++++>>bpm xml import compile failed; error=" + error.getClass().getName());
            return false;
        }
    }

    private boolean declaresTargetType(JavaCompiler compiler, String classPath, String source) throws Exception {
        // jmcode can return success for a source that produces no class. Parse declarations only.
        // Use the JDK compiler's class loader because Java 8 may load tools.jar separately.
        ClassLoader loader = compiler.getClass().getClassLoader();
        Class<?> javacTask = Class.forName("com.sun.source.util.JavacTask", false, loader);
        Class<?> compilationUnit = Class.forName("com.sun.source.tree.CompilationUnitTree", false, loader);
        Class<?> classTree = Class.forName("com.sun.source.tree.ClassTree", false, loader);
        Method getPackageName = compilationUnit.getMethod("getPackageName");
        Method getTypeDecls = compilationUnit.getMethod("getTypeDecls");
        Method getSimpleName = classTree.getMethod("getSimpleName");
        try (StandardJavaFileManager files = compiler.getStandardFileManager(null, null, StandardCharsets.UTF_8)) {
            JavaCompiler.CompilationTask task = compiler.getTask(null, files, diagnostic -> {},
                    Collections.singletonList("-proc:none"), null,
                    Collections.singletonList(new DyJavaFileObject(classPath, source)));
            Iterable<?> units = (Iterable<?>) javacTask.getMethod("parse").invoke(task);
            for (Object unit : units) {
                Object packageName = getPackageName.invoke(unit);
                String prefix = packageName == null ? "" : packageName + ".";
                for (Object type : (Iterable<?>) getTypeDecls.invoke(unit)) {
                    if (classTree.isInstance(type) && classPath.equals(prefix + getSimpleName.invoke(type))) {
                        return true;
                    }
                }
            }
            return false;
        }
    }

    private Connection newConnection() throws Exception {
        String pool = Tools.getProperty("JndiType");
        // Rdb.getNewConnection incorrectly returns the thread connection for Druid in
        // this platform version. Use its pool's new-connection API explicitly.
        return "2".equals(pool) || "druid".equals(pool)
                ? PoolManagerDruid.getNewConnection("default") : Rdb.getNewConnection("default");
    }

    private boolean lock(Connection conn, String table, String id) throws Exception {
        String product = conn.getMetaData().getDatabaseProductName().toLowerCase();
        String sql = product.contains("microsoft") || product.contains("sql server")
                ? "select WF_ORUNID from " + table + " with (UPDLOCK, ROWLOCK) where WF_ORUNID=?"
                : "select WF_ORUNID from " + table + " where WF_ORUNID=? for update";
        try (PreparedStatement statement = conn.prepareStatement(sql)) {
            statement.setQueryTimeout(30);
            statement.setString(1, id);
            try (ResultSet rs = statement.executeQuery()) { return rs.next(); }
        }
    }

    private Document load(Connection conn, String table, String id) {
        Document[] docs = Rdb.getAllDocumentsBySql(conn, table,
                "select * from " + table + " where WF_ORUNID=?", 1, 2, new Object[] { id });
        if (docs == null || docs.length > 1) { throw new IllegalStateException("Invalid record query"); }
        return docs.length == 0 ? null : docs[0];
    }

    private String parameter(HashMap<String, Object> params, String name) {
        String value = optionalParameter(params, name);
        if (value == null) { throw new IllegalArgumentException("Missing parameter"); }
        return value;
    }

    private String optionalParameter(HashMap<String, Object> params, String name) {
        if (params != null && params.containsKey(name)) {
            Object value = params.get(name);
            if (!(value instanceof String)) { throw new IllegalArgumentException("String required"); }
            return (String) value;
        }
        HttpServletRequest request = BeanCtx.getRequest();
        String[] values = request == null ? null : request.getParameterValues(name);
        if (values == null) { return null; }
        if (values.length != 1) { throw new IllegalArgumentException("Duplicate parameter"); }
        return values[0];
    }

    private String token(String value) {
        if (value == null || !value.matches("[A-Za-z0-9_.-]{1,200}")) {
            throw new IllegalArgumentException("Invalid identity");
        }
        return value;
    }

    private String hashParameter(String value) {
        if (!value.matches("[a-f0-9]{64}")) { throw new IllegalArgumentException("Invalid hash"); }
        return value;
    }

    private String decode(String value) throws Exception {
        if (value.length() > ((MAX_FIELD_BYTES + 2) / 3) * 4 || !value.matches("[A-Za-z0-9+/]*={0,2}")) {
            throw new IllegalArgumentException("Invalid Base64");
        }
        byte[] bytes = Base64.getDecoder().decode(value);
        if (bytes.length > MAX_FIELD_BYTES || !Base64.getEncoder().encodeToString(bytes).equals(value)) {
            throw new IllegalArgumentException("Invalid content size or Base64");
        }
        String text;
        try {
            text = StandardCharsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString();
        } catch (java.nio.charset.CharacterCodingException ex) {
            throw new IllegalArgumentException("Invalid UTF-8");
        }
        for (int offset = 0; offset < text.length();) {
            int c = text.codePointAt(offset);
            if (!(c == 9 || c == 10 || c == 13 || (c >= 32 && c <= 0xD7FF)
                    || (c >= 0xE000 && c <= 0xFFFD) || (c >= 0x10000 && c <= 0x10FFFF))) {
                throw new IllegalArgumentException("Invalid XML character");
            }
            offset += Character.charCount(c);
        }
        return text;
    }

    private String sha256(String text) throws Exception {
        byte[] bytes = MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
        StringBuilder result = new StringBuilder();
        for (byte b : bytes) { result.append(String.format("%02x", b & 255)); }
        return result.toString();
    }

    private String snapshot(Document doc, String table, String status, String requestId) {
        org.dom4j.Document xml = DocumentHelper.createDocument();
        xml.setXMLEncoding("UTF-8");
        Element root = xml.addElement("documents").addAttribute("status", status).addAttribute("request_id", requestId);
        Element item = root.addElement("Items");
        doc.s("WF_OrTableName", table);
        for (String name : doc.getAllItemsName()) {
            item.addElement("WFItem").addAttribute("name", name).setText(doc.g(name));
        }
        return xml.asXML().replace("\r", "&#13;");
    }

    private String output(String value) throws Exception {
        HttpServletResponse response = BeanCtx.getResponse();
        if (response == null) { return value; }
        response.getWriter().write(value);
        return "";
    }

    private String error(int status, String code) throws Exception {
        HttpServletResponse response = BeanCtx.getResponse();
        if (response != null) { response.setStatus(status); }
        org.dom4j.Document xml = DocumentHelper.createDocument();
        xml.addElement("error").addAttribute("code", code);
        return output(xml.asXML());
    }
}
