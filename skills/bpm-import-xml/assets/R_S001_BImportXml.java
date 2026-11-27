package cn.linkey.rulelib.S001;

import java.nio.ByteBuffer;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.util.Base64;
import java.util.HashMap;

import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

import org.dom4j.DocumentHelper;
import org.dom4j.Element;

import cn.linkey.dao.PoolManagerDruid;
import cn.linkey.dao.Rdb;
import cn.linkey.dao.RdbCache;
import cn.linkey.doc.Document;
import cn.linkey.factory.BeanCtx;
import cn.linkey.rule.LinkeyRule;
import cn.linkey.rule.RuleConfig;
import cn.linkey.util.Tools;

/**
 * Existing page/form content only. read returns a full snapshot; apply locks the row,
 * checks old field hashes, saves both fields in one transaction, then invalidates cache.
 * Base64 payloads preserve apostrophes through WF_RunRule's Rdb.formatArg processing.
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
            String user = BeanCtx.getUserid();
            if (Tools.isBlank(user) || "Anonymous".equalsIgnoreCase(user)) {
                return error(401, "FORBIDDEN");
            }
            HttpServletRequest request = BeanCtx.getRequest();
            if (request != null) {
                // WF_RunRule checks configured roles for SOAP. Direct HTTP needs its own rule check.
                Document ruleDoc = ((RuleConfig) BeanCtx.getBean("RuleConfig")).getRuleDoc("R_S001_BImportXml");
                String roles = ruleDoc.g("Roles");
                if (Tools.isBlank(roles) || !BeanCtx.getLinkeyUser().inRoles(user, roles)) {
                    return error(403, "FORBIDDEN");
                }
                if (!"POST".equalsIgnoreCase(request.getMethod())) {
                    return error(405, "POST_REQUIRED");
                }
            }
            String action = parameter(params, "action");
            String kind = parameter(params, "target_type");
            String table, numberField, bodyField, prefix;
            if ("page".equals(kind)) {
                table = "BPM_PAGELIST"; numberField = "PAGENUM"; bodyField = "PAGEBODY"; prefix = "P_";
            } else if ("form".equals(kind)) {
                table = "BPM_FORMLIST"; numberField = "FORMNUMBER"; bodyField = "FORMBODY"; prefix = "F_";
            } else {
                return error(400, "INVALID_PARAMETERS");
            }
            String id = token(parameter(params, "record_id"));
            String number = token(parameter(params, "target_num"));
            String appid = token(parameter(params, "appid"));
            if (!number.startsWith(prefix) || number.length() <= 2
                    || !("read".equals(action) || "apply".equals(action))) {
                return error(400, "INVALID_PARAMETERS");
            }
            String desiredBody = null, desiredJs = null, expectedBody = null, expectedJs = null;
            String requestId = "";
            if ("apply".equals(action)) {
                desiredBody = decode(parameter(params, bodyField.toLowerCase() + "_b64"));
                desiredJs = decode(parameter(params, "jsheader_b64"));
                expectedBody = hashParameter(parameter(params, "expected_" + bodyField.toLowerCase() + "_sha256"));
                expectedJs = hashParameter(parameter(params, "expected_jsheader_sha256"));
                requestId = token(parameter(params, "request_id"));
            }
            conn = newConnection();
            conn.setAutoCommit(false);
            if ("apply".equals(action) && !lock(conn, table, id)) {
                return error(404, "RECORD_NOT_FOUND");
            }
            Document doc = load(conn, table, id);
            if (doc == null) {
                return error(404, "RECORD_NOT_FOUND");
            }
            if (!id.equals(doc.g("WF_OrUnid")) || !number.equals(doc.g(numberField))
                    || !appid.equals(doc.g("WF_Appid"))) {
                return error(409, "IDENTITY_MISMATCH");
            }
            if (!doc.hasItem(bodyField) || !doc.hasItem("JSHEADER")) {
                return error(400, "INVALID_PARAMETERS");
            }
            if ("read".equals(action)) {
                return output(snapshot(doc, table, "read", ""));
            }
            boolean same = desiredBody.equals(doc.g(bodyField)) && desiredJs.equals(doc.g("JSHEADER"));
            if (!same && (!expectedBody.equals(sha256(doc.g(bodyField))) || !expectedJs.equals(sha256(doc.g("JSHEADER"))))) {
                return error(409, "VERSION_CONFLICT");
            }
            if (!same) {
                doc.s(bodyField, desiredBody);
                doc.s("JSHEADER", desiredJs);
                BeanCtx.setDocNotEncode();
                if (doc.save(conn, table) < 1) {
                    throw new IllegalStateException("Save failed");
                }
                // Check persisted values on the same connection before committing.
                doc = load(conn, table, id);
                if (doc == null || !desiredBody.equals(doc.g(bodyField)) || !desiredJs.equals(doc.g("JSHEADER"))) {
                    throw new IllegalStateException("Persisted field mismatch");
                }
            }
            String result = snapshot(doc, table, same ? "unchanged" : "applied", requestId);
            conn.commit();
            committed = true;
            if (!same) {
                RdbCache.remove("TempCache", number);
                BeanCtx.userlog(id, "同步设计内容", "bpm-import-xml " + number + " request=" + requestId,
                        "body_sha256=" + sha256(desiredBody) + ";jsheader_sha256=" + sha256(desiredJs));
            }
            return output(result);
        } catch (IllegalArgumentException ex) {
            return error(committed ? 500 : 400, committed ? "POST_COMMIT_FAILED" : "INVALID_PARAMETERS");
        } catch (Exception ex) {
            // Do not put source code, Base64 payloads or credentials in exception messages.
            BeanCtx.log(ex, "E", "R_S001_BImportXml failed; committed=" + committed);
            return error(500, committed ? "POST_COMMIT_FAILED" : "SAVE_FAILED");
        } finally {
            if (conn != null) {
                try { if (!committed) { conn.rollback(); } }
                finally { conn.close(); }
            }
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
        if (params != null && params.containsKey(name)) {
            Object value = params.get(name);
            if (!(value instanceof String)) { throw new IllegalArgumentException("String required"); }
            return (String) value;
        }
        HttpServletRequest request = BeanCtx.getRequest();
        String[] values = request == null ? null : request.getParameterValues(name);
        if (values == null || values.length != 1) { throw new IllegalArgumentException("Missing or duplicate parameter"); }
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
